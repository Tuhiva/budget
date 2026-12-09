#!/usr/bin/env python3
"""Serveur de l'appli « Budget » (suivi des dépenses de Tuhiva et de ses proches).

Bibliothèque standard Python uniquement (aucune installation nécessaire).
Il sert la page, et lit/écrit les « carnets » (un budget = un carnet) dans des fichiers JSON.
Une instance par environnement (prod ou test), chacune avec son propre dossier de données.

Variables d'environnement :
  BUDGET_ENV           prod | test            (défaut : test)
  BUDGET_PORT          port d'écoute          (défaut : 8716)
  BUDGET_HOST          adresse d'écoute       (défaut : 127.0.0.1, Caddy se charge de l'extérieur)
  BUDGET_STATIC_DIR    dossier de index.html  (défaut : dossier de ce fichier)
  BUDGET_DATA_DIR      dossier des données    (défaut : <STATIC_DIR>/donnees)
  BUDGET_SAUVEGARDES   nombre de sauvegardes gardées par carnet (défaut : 200)
  BUDGET_PORTAIL       adresse interne du portail de comptes (http://127.0.0.1:9091) : l'appli a son propre écran
                       de connexion et demande elle-même au portail (comme le ferry et « Prêt de maman »).
  BUDGET_PORTAIL_URL   adresse publique du portail (défaut : https://compte.tuhiva.fr)
  BUDGET_HOTE          adresse publique de cette appli (défaut : budget.tuhiva.fr, ou budget-test.tuhiva.fr en test)
  BUDGET_LOCAL=1       essai sur un ordinateur, sans portail : le compte est lu dans les en-têtes Remote-* (ou
                       c'est Tuhiva s'il n'y en a pas). Sans BUDGET_PORTAIL ni BUDGET_LOCAL, le serveur refuse
                       de démarrer : sur le VPS, personne ne doit pouvoir entrer sans mot de passe.

Les carnets :
  - chaque compte du groupe « budget » a son carnet perso (« Mon budget »), que lui seul voit ;
  - chacun peut créer des carnets partagés (budget à deux, vacances…) et choisir qui y entre (par e-mail).
    Tous les membres d'un carnet partagé y notent leurs dépenses ; seul celui qui l'a créé change son nom,
    ses membres, ou le supprime. Un membre peut le quitter.
  - les photos de tickets de caisse sont gardées à part (photos/<carnet>/<id>.jpg) et ne se lisent que par
    les membres du carnet.
"""
import datetime
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ENV = "prod" if os.environ.get("BUDGET_ENV", "test").strip().lower() == "prod" else "test"
PORT = int(os.environ.get("BUDGET_PORT", "8716"))
HOST = os.environ.get("BUDGET_HOST", "127.0.0.1")
STATIC = Path(os.environ.get("BUDGET_STATIC_DIR") or Path(__file__).resolve().parent).resolve()
DATA_DIR = Path(os.environ.get("BUDGET_DATA_DIR") or STATIC / "donnees").resolve()
CARNETS = DATA_DIR / "carnets"
PHOTOS = DATA_DIR / "photos"
SUPPRIMES = DATA_DIR / "supprimes"
SAUVEGARDES = DATA_DIR / "sauvegardes"
GARDER = int(os.environ.get("BUDGET_SAUVEGARDES", "200"))
TAILLE_MAX = 8_000_000           # un carnet entier (JSON)
PHOTO_MAX = 5_000_000            # une photo de ticket (la page la réduit avant de l'envoyer)
LOCAL = os.environ.get("BUDGET_LOCAL") == "1"
LOCAL_EMAIL = "tuhiva@msn.com"   # le compte utilisé en essai local quand il n'y a pas d'en-têtes Remote-*
CARNETS_MAX = 20                 # carnets partagés créés par une même personne

# ---------------------------------------------------------------------------------------------------------------------
# Connexion par l'appli elle-même (comme le ferry et « Prêt de maman ») : sur iPhone, une appli installée sur l'écran
# d'accueil se connecte mal quand elle doit passer par une autre adresse. L'écran de connexion de l'appli envoie donc
# l'e-mail et le mot de passe au portail (Authelia) en interne, vérifie que le compte a accès à cette appli (groupe
# « budget »), puis ouvre sa propre session de 90 jours. Les en-têtes Remote-* reçus ne sont JAMAIS crus dans ce mode.
# ---------------------------------------------------------------------------------------------------------------------
PORTAIL = (os.environ.get("BUDGET_PORTAIL") or "").strip().rstrip("/")
PORTAIL_URL = (os.environ.get("BUDGET_PORTAIL_URL") or "https://compte.tuhiva.fr").strip().rstrip("/")
PORTAIL_HOTE = urllib.parse.urlsplit(PORTAIL_URL).netloc
PORTAIL_COOKIE = os.environ.get("BUDGET_PORTAIL_COOKIE") or "authelia_session"
HOTE = (os.environ.get("BUDGET_HOTE") or ("budget.tuhiva.fr" if ENV == "prod" else "budget-test.tuhiva.fr")).strip()
COOKIE = "bg"
SESSION_JOURS = 90
FICHIER_SESSIONS = DATA_DIR / "sessions.json"
PORTAIL_CACHE = float(os.environ.get("BUDGET_PORTAIL_CACHE", "60"))   # le portail n'est réinterrogé qu'une fois par minute
PORTAIL_KO = "Le portail de comptes ne répond pas, réessaie dans un moment"
MAUVAIS = "E-mail ou mot de passe incorrect"
SANS_ACCES = "Ce compte n'a pas accès à Budget : demande-le à Tuhiva."
ESSAIS_MAX, ESSAIS_FENETRE = 10, 15 * 60                              # mauvais mots de passe par appareil

VERROU_SESSIONS = threading.Lock()
SESSIONS = {}          # empreinte du jeton → {email, nom, admin, exp}
VUS = {}               # empreinte du cookie du portail → (heure, réponse)
ESSAIS = {}            # adresse → heures des mauvais mots de passe
portail_en_panne = 0.0


class Refus(Exception):
    """Réponse d'erreur à renvoyer telle quelle (401 : connexion requise, 403, 429, 503…)."""

    def __init__(self, code, message, **plus):
        super().__init__(message)
        self.code, self.message, self.plus = code, message, plus


def empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def charger_sessions():
    try:
        with open(FICHIER_SESSIONS, encoding="utf-8") as f:
            lues = json.load(f)
    except (OSError, ValueError):
        return
    maintenant = time.time()
    for k, v in (lues.items() if isinstance(lues, dict) else []):
        if isinstance(v, dict) and isinstance(v.get("exp"), (int, float)) and v["exp"] > maintenant and v.get("email"):
            SESSIONS[k] = v


def garder_sessions():
    """À appeler avec VERROU_SESSIONS pris. Fichier lisible par l'appli seulement."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = FICHIER_SESSIONS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(SESSIONS, f, ensure_ascii=False)
    os.replace(tmp, FICHIER_SESSIONS)


def cookie_correct(v):
    return bool(v) and len(v) <= 4096 and all(0x21 <= ord(c) <= 0x7e and c not in '",;\\' for c in v)


def appel_portail(methode, chemin, entetes, corps=None):
    """Appelle le portail en interne. Renvoie (code, en-têtes [(nom, valeur)], texte)."""
    u = urllib.parse.urlsplit(PORTAIL)
    cx = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=8)
    try:
        h = {"X-Forwarded-Proto": "https", "Accept": "application/json"}
        h.update(entetes)
        donnees = None
        if corps is not None:
            donnees = json.dumps(corps).encode("utf-8")
            h["Content-Type"] = "application/json"
        cx.request(methode, chemin, body=donnees, headers=h)
        r = cx.getresponse()
        return r.status, r.getheaders(), r.read(200000).decode("utf-8", "replace")
    finally:
        cx.close()


def entete(liste, nom):
    return next((v for k, v in liste if k.lower() == nom), "")


def cookies_poses(liste):
    return [v for k, v in liste if k.lower() == "set-cookie"]


def qui_au_portail(valeur, ip, frais=False):
    """Qui est connecté au portail avec ce cookie : {email, nom, admin}, "refus" (compte sans accès à l'appli) ou None."""
    global portail_en_panne
    if not cookie_correct(valeur):
        return None
    cle, maintenant = empreinte(valeur), time.time()
    vu = VUS.get(cle)
    if vu and not frais and maintenant - vu[0] < PORTAIL_CACHE:
        return vu[1]
    if not frais and maintenant - portail_en_panne < min(PORTAIL_CACHE, 30):
        raise Refus(503, PORTAIL_KO)       # portail en panne : on ne le réinterroge pas à chaque requête
    try:
        code, h, texte = appel_portail("GET", "/api/authz/forward-auth", {
            "Cookie": f"{PORTAIL_COOKIE}={valeur}", "X-Forwarded-Method": "GET", "X-Forwarded-Host": HOTE,
            "X-Forwarded-Uri": "/", "X-Forwarded-For": ip})
    except (OSError, http.client.HTTPException) as e:
        portail_en_panne = maintenant
        sys.stderr.write(f"[{ENV}] portail : {e}\n")
        raise Refus(503, PORTAIL_KO)
    portail_en_panne = 0.0
    r = None
    if code == 200:
        email = entete(h, "remote-email").strip().lower()
        nom = entete(h, "remote-name")
        try:
            nom = nom.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        nom = "".join(c for c in nom if c not in "\r\n<>").strip()[:60]
        groupes = [g.strip() for g in entete(h, "remote-groups").split(",") if g.strip()]
        if "@" in email:
            r = {"email": email, "nom": nom, "admin": "admins" in groupes}
        else:
            sys.stderr.write(f"[{ENV}] portail : vérification sans e-mail\n")
    elif code == 403:
        r = "refus"
    elif code >= 500:
        sys.stderr.write(f"[{ENV}] portail : réponse {code}\n")
        raise Refus(503, PORTAIL_KO)
    elif frais:
        sys.stderr.write(f"[{ENV}] portail : vérification juste après la connexion, réponse {code} {texte[:200]!r}\n")
    if len(VUS) > 2000:
        VUS.clear()
    VUS[cle] = (maintenant, r)
    return r


def compter_essai(cle):
    """Mauvais mot de passe : compté par appareil. Trop d'erreurs → cet appareil attend."""
    maintenant = time.time()
    if len(ESSAIS) > 5000:
        ESSAIS.clear()
    ESSAIS[cle] = [t for t in ESSAIS.get(cle, []) if maintenant - t < ESSAIS_FENETRE] + [maintenant]


def trop_d_essais(cle):
    maintenant = time.time()
    return len([t for t in ESSAIS.get(cle, []) if maintenant - t < ESSAIS_FENETRE]) >= ESSAIS_MAX


VERROU = threading.Lock()

ENTETES_SECU = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; font-src data:; "
        "img-src 'self' data: blob:; connect-src 'self'; manifest-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}

# ----- Données -------------------------------------------------------------------------------------------------------
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MOIS = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
ID_CARNET = re.compile(r"^[pc][0-9a-f]{12,32}$")
ID_PHOTO = re.compile(r"^[0-9a-f]{32}$")
EMAIL = re.compile(r"^[^@\s<>\"]{1,100}@[^@\s<>\"]{1,100}$")
COULEUR = re.compile(r"^#[0-9a-fA-F]{6}$")
MOYENS = ("carte", "especes", "virement", "cheque", "autre")
TYPES = ("depense", "revenu")
MONTANT_MAX = 10_000_000_000     # 10 milliards de F

# Catégories de départ (choisies avec Tuhiva le 03/12/2026). Chacun peut ensuite les changer dans son carnet.
CATEGORIES = [
    ("logement", "Logement", "#6B4226", "depense"),
    ("courses", "Courses", "#B5532A", "depense"),
    ("resto", "Restaurants et sorties", "#9C2F4A", "depense"),
    ("transport", "Transport (essence, ferry)", "#2F5D6B", "depense"),
    ("voiture", "Voiture", "#4B5563", "depense"),
    ("sante", "Santé", "#3F7D5C", "depense"),
    ("telecom", "Téléphone et internet", "#5B4B8A", "depense"),
    ("abonnements", "Abonnements", "#8A6D2F", "depense"),
    ("loisirs", "Loisirs", "#2E7D7A", "depense"),
    ("vetements", "Vêtements", "#A8476B", "depense"),
    ("cadeaux", "Cadeaux", "#B86E12", "depense"),
    ("maman", "Remboursement à maman", "#8E3B2E", "depense"),
    ("divers", "Divers", "#7E6450", "depense"),
    ("salaire", "Salaire", "#4A6B37", "revenu"),
    ("autresrevenus", "Autres revenus", "#2F6B4F", "revenu"),
]


def date_correcte(texte):
    if not isinstance(texte, str) or not DATE.match(texte):
        return False
    try:
        datetime.date.fromisoformat(texte)
    except ValueError:
        return False
    return True


def id_perso(email):
    return "p" + hashlib.sha256(("budget:" + email).encode("utf-8")).hexdigest()[:16]


def carnet_neuf(type_, nom, proprietaire, nom_proprietaire="", membres=()):
    cats = [{"id": i, "nom": n, "couleur": c, "type": t} for i, n, c, t in CATEGORIES
            if not (type_ == "partage" and i == "maman")]
    tous = [proprietaire] + [m for m in membres if m != proprietaire]
    return {"version": 1, "nom": nom, "type": type_, "proprietaire": proprietaire, "membres": tous,
            "noms": {proprietaire: nom_proprietaire} if nom_proprietaire else {},
            "categories": cats, "operations": [], "recurrentes": []}


def fichier(cid):
    return CARNETS / f"{cid}.json"


def lire(cid):
    """{rev, data} ou None si le carnet n'existe pas."""
    f = fichier(cid)
    if not f.exists():
        return None
    with open(f, encoding="utf-8") as fh:
        contenu = json.load(fh)
    return {"rev": int(contenu.get("rev", 0)), "data": contenu.get("data")}


def tous_les_carnets():
    r = []
    if CARNETS.is_dir():
        for f in sorted(CARNETS.glob("*.json")):
            if ID_CARNET.match(f.stem):
                try:
                    lu = lire(f.stem)
                except (OSError, ValueError) as e:
                    sys.stderr.write(f"[{ENV}] carnet illisible {f.name} : {e}\n")
                    continue
                if lu and isinstance(lu.get("data"), dict):
                    r.append((f.stem, lu))
    return r


def ecrire(cid, rev, data):
    CARNETS.mkdir(parents=True, exist_ok=True)
    SAUVEGARDES.mkdir(parents=True, exist_ok=True)
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    contenu = json.dumps({"rev": rev, "maj": maintenant.isoformat(timespec="seconds"), "env": ENV, "data": data},
                         ensure_ascii=False, separators=(",", ":"))
    f = fichier(cid)
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(contenu)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)
    # Une copie horodatée à chaque modification, on garde les plus récentes de chaque carnet.
    (SAUVEGARDES / f"{cid}-{maintenant:%Y%m%d-%H%M%S}-r{rev}.json").write_text(contenu, encoding="utf-8")
    anciennes = sorted(SAUVEGARDES.glob(f"{cid}-*.json"))
    for vieux in anciennes[:-GARDER] if GARDER > 0 else []:
        try:
            vieux.unlink()
        except OSError:
            pass


def texte_ok(v, maxi, vide=True):
    return isinstance(v, str) and len(v) <= maxi and (vide or v.strip() != "")


def entier_ok(v, mini, maxi):
    return isinstance(v, int) and not isinstance(v, bool) and mini <= v <= maxi


def valide(data):
    """Renvoie None si le carnet est correct, sinon la raison."""
    if not isinstance(data, dict):
        return "le carnet doit être un objet"
    if not texte_ok(data.get("nom"), 40, vide=False):
        return "nom du carnet invalide"
    cats = data.get("categories")
    if not isinstance(cats, list) or not 1 <= len(cats) <= 80:
        return "catégories invalides"
    ids = {}
    for c in cats:
        if not isinstance(c, dict) or set(c) - {"id", "nom", "couleur", "type", "plafond", "archivee"}:
            return "catégorie invalide"
        if not isinstance(c.get("id"), str) or not ID.match(c["id"]) or c["id"] in ids:
            return f"identifiant de catégorie invalide : {c.get('id')!r}"
        if not texte_ok(c.get("nom"), 40, vide=False) or not isinstance(c.get("couleur"), str) or not COULEUR.match(c["couleur"]):
            return f"catégorie invalide : {c['id']}"
        if c.get("type") not in TYPES:
            return f"type de catégorie invalide : {c['id']}"
        if "plafond" in c and not entier_ok(c["plafond"], 1, MONTANT_MAX):
            return f"plafond invalide : {c['id']}"
        if "archivee" in c and not isinstance(c["archivee"], bool):
            return f"catégorie invalide : {c['id']}"
        ids[c["id"]] = c["type"]
    ops = data.get("operations")
    if not isinstance(ops, list) or len(ops) > 50000:
        return "opérations invalides"
    vus = set()
    cles_op = {"id", "type", "montant", "date", "cat", "note", "moyen", "photo", "par", "rec", "mois", "cree"}
    for o in ops:
        if not isinstance(o, dict) or set(o) - cles_op:
            return "opération invalide"
        if not isinstance(o.get("id"), str) or not ID.match(o["id"]) or o["id"] in vus:
            return f"identifiant d'opération invalide : {o.get('id')!r}"
        vus.add(o["id"])
        if o.get("type") not in TYPES or not entier_ok(o.get("montant"), 1, MONTANT_MAX) or not date_correcte(o.get("date")):
            return f"opération invalide (type, montant ou date) : {o['id']}"
        if ids.get(o.get("cat")) != o["type"]:
            return f"catégorie inconnue pour l'opération {o['id']}"
        if "note" in o and not texte_ok(o["note"], 200):
            return f"note trop longue : {o['id']}"
        if "moyen" in o and o["moyen"] not in MOYENS:
            return f"moyen de paiement inconnu : {o['id']}"
        if "photo" in o and (not isinstance(o["photo"], str) or not ID_PHOTO.match(o["photo"])):
            return f"photo invalide : {o['id']}"
        if "par" in o and (not isinstance(o["par"], str) or not EMAIL.match(o["par"])):
            return f"« par » invalide : {o['id']}"
        if "rec" in o and (not isinstance(o["rec"], str) or not ID.match(o["rec"])):
            return f"« rec » invalide : {o['id']}"
        if "mois" in o and (not isinstance(o["mois"], str) or not MOIS.match(o["mois"])):
            return f"« mois » invalide : {o['id']}"
        if "cree" in o and not texte_ok(o["cree"], 40):
            return f"« cree » invalide : {o['id']}"
    recs = data.get("recurrentes")
    if not isinstance(recs, list) or len(recs) > 300:
        return "dépenses récurrentes invalides"
    vus = set()
    cles_rec = {"id", "type", "montant", "cat", "note", "moyen", "jour", "debut", "fin", "sautes", "par"}
    for r in recs:
        if not isinstance(r, dict) or set(r) - cles_rec:
            return "récurrente invalide"
        if not isinstance(r.get("id"), str) or not ID.match(r["id"]) or r["id"] in vus:
            return "identifiant de récurrente invalide"
        vus.add(r["id"])
        if r.get("type") not in TYPES or not entier_ok(r.get("montant"), 1, MONTANT_MAX) or ids.get(r.get("cat")) != r["type"]:
            return f"récurrente invalide : {r['id']}"
        if not entier_ok(r.get("jour"), 1, 31) or not isinstance(r.get("debut"), str) or not MOIS.match(r["debut"]):
            return f"récurrente invalide (jour ou début) : {r['id']}"
        if "fin" in r and (not isinstance(r["fin"], str) or not MOIS.match(r["fin"]) or r["fin"] < r["debut"]):
            return f"fin de récurrente invalide : {r['id']}"
        if "note" in r and not texte_ok(r["note"], 200):
            return f"note trop longue : {r['id']}"
        if "moyen" in r and r["moyen"] not in MOYENS:
            return f"moyen de paiement inconnu : {r['id']}"
        if "par" in r and (not isinstance(r["par"], str) or not EMAIL.match(r["par"])):
            return f"« par » invalide : {r['id']}"
        s = r.get("sautes", [])
        if not isinstance(s, list) or len(s) > 2000 or any(not isinstance(m, str) or not MOIS.match(m) for m in s):
            return f"mois sautés invalides : {r['id']}"
    # Objectifs d'épargne (demande de Tuhiva, 07/12/2026) : la jauge se remplit avec les versements notés à la main
    objs = data.get("objectifs", [])
    if not isinstance(objs, list) or len(objs) > 50:
        return "objectifs d'épargne invalides"
    vus = set()
    for b in objs:
        if not isinstance(b, dict) or set(b) - {"id", "nom", "cible", "echeance", "couleur", "versements", "cree"}:
            return "objectif invalide"
        if not isinstance(b.get("id"), str) or not ID.match(b["id"]) or b["id"] in vus:
            return "identifiant d'objectif invalide"
        vus.add(b["id"])
        if not texte_ok(b.get("nom"), 40, vide=False) or not entier_ok(b.get("cible"), 1, MONTANT_MAX):
            return f"objectif invalide : {b['id']}"
        if "echeance" in b and (not isinstance(b["echeance"], str) or not MOIS.match(b["echeance"])):
            return f"échéance invalide : {b['id']}"
        if "couleur" in b and (not isinstance(b["couleur"], str) or not COULEUR.match(b["couleur"])):
            return f"couleur invalide : {b['id']}"
        if "cree" in b and not texte_ok(b["cree"], 40):
            return f"objectif invalide : {b['id']}"
        vs = b.get("versements", [])
        if not isinstance(vs, list) or len(vs) > 5000:
            return f"versements invalides : {b['id']}"
        for v in vs:
            if not isinstance(v, dict) or set(v) - {"id", "date", "montant", "par", "note"} or not isinstance(v.get("id"), str) or not ID.match(v["id"]):
                return f"versement invalide : {b['id']}"
            if not entier_ok(v.get("montant"), -MONTANT_MAX, MONTANT_MAX) or v["montant"] == 0 or not date_correcte(v.get("date")):
                return f"versement invalide : {b['id']}"
            if "par" in v and (not isinstance(v["par"], str) or not EMAIL.match(v["par"])):
                return f"versement invalide : {b['id']}"
            if "note" in v and not texte_ok(v["note"], 200):
                return f"versement invalide : {b['id']}"
    # Remboursements entre membres d'un carnet partagé (« Marquer comme remboursé »)
    rbs = data.get("remboursements", [])
    if not isinstance(rbs, list) or len(rbs) > 5000:
        return "remboursements invalides"
    vus = set()
    for r in rbs:
        if not isinstance(r, dict) or set(r) - {"id", "de", "a", "montant", "date", "cree"}:
            return "remboursement invalide"
        if not isinstance(r.get("id"), str) or not ID.match(r["id"]) or r["id"] in vus:
            return "identifiant de remboursement invalide"
        vus.add(r["id"])
        if any(not isinstance(r.get(k), str) or not EMAIL.match(r[k]) for k in ("de", "a")) or r["de"] == r["a"]:
            return f"remboursement invalide : {r['id']}"
        if not entier_ok(r.get("montant"), 1, MONTANT_MAX) or not date_correcte(r.get("date")):
            return f"remboursement invalide : {r['id']}"
        if "cree" in r and not texte_ok(r["cree"], 40):
            return f"remboursement invalide : {r['id']}"
    noms = data.get("noms", {})
    if not isinstance(noms, dict) or len(noms) > 50 or any(not texte_ok(v, 60) for v in noms.values()):
        return "noms invalides"
    membres = data.get("membres")
    if not isinstance(membres, list) or not 1 <= len(membres) <= 20 or \
            any(not isinstance(m, str) or not EMAIL.match(m) for m in membres) or len(set(membres)) != len(membres):
        return "membres invalides"
    return None


def nettoyer_membres(liste, proprietaire):
    propres = [proprietaire]
    for m in liste:
        m = m.strip().lower()
        if m and m not in propres:
            propres.append(m)
    return propres


def ranger(data):
    """Ordre stable des clés et des opérations (par date)."""
    data = dict(data)
    data["operations"] = sorted(data["operations"], key=lambda o: (o["date"], o.get("cree", ""), o["id"]))
    return {k: data[k] for k in ("version", "nom", "type", "proprietaire", "membres", "noms", "categories",
                                 "operations", "recurrentes", "objectifs", "remboursements") if k in data}


def nettoyer_photos(cid, data):
    """Retire les photos de tickets qui ne servent plus (gardées 2 jours, le temps qu'une dépense en cours soit notée)."""
    dossier = PHOTOS / cid
    if not dossier.is_dir():
        return
    utiles = {o["photo"] for o in data.get("operations", []) if o.get("photo")}
    limite = time.time() - 2 * 86400
    for f in dossier.glob("*.jpg"):
        try:
            if f.stem not in utiles and f.stat().st_mtime < limite:
                f.unlink()
        except OSError:
            pass


# ---------- lecture des relevés et des tickets (API Claude), demande de Tuhiva le 04/12/2026 ----------
# Même façon de faire que le ferry : clé saisie par un administrateur du portail dans Réglages (gardée dans
# donnees/config.json, droits 600, jamais renvoyée) ou variable ANTHROPIC_API_KEY. Claude propose des opérations,
# la page les montre pour vérification : rien n'est enregistré sans que la personne valide.
FICHIER_CONFIG = DATA_DIR / "config.json"
IA_MODELE = os.environ.get("BUDGET_AI_MODEL") or "claude-sonnet-5-5"
IA_URL = urllib.parse.urlsplit((os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/") + "/v1/messages")
IA_PAR_JOUR = 20                 # analyses par personne et par jour
IA_FICHIERS = 5                  # fichiers par analyse
IA_TAILLE = 24_000_000           # requête entière (fichiers en base64)
PARITE_EUR = 8.38 / 1000         # 1 000 F = 8,38 €
CLE_API = re.compile(r"^sk-ant-[A-Za-z0-9_-]{20,200}$")
VERROU_IA = threading.Lock()
IA_COMPTE = {}                   # (e-mail, jour) → nombre d'analyses


def lire_config():
    try:
        c = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def ecrire_config(c):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = FICHIER_CONFIG.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False)
    os.replace(tmp, FICHIER_CONFIG)


def cle_ia():
    return (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or lire_config().get("anthropicKey") or ""


def consigne_ia(cats, aujourdhui):
    dep = "\n".join(f'- "{c["id"]}" : {c["nom"]}' for c in cats if c.get("type") == "depense" and not c.get("archivee"))
    rev = "\n".join(f'- "{c["id"]}" : {c["nom"]}' for c in cats if c.get("type") == "revenu" and not c.get("archivee"))
    return f"""Tu aides à remplir une appli de suivi des dépenses, en francs Pacifique (F CFP, XPF). On est le {aujourdhui}.
On te donne un ou plusieurs documents : relevé de compte ou de carte bancaire (PDF ou capture d'écran), ticket de caisse, ticket de carte bancaire (TPE), facture.
Lis-les et liste les opérations (dépenses et revenus) à noter.

Règles :
- Montants en F CFP entiers. Si un montant n'est qu'en euros, donne "eur" (nombre, ex. 12.99) et mets "xpf" à null : l'appli convertira (1 000 F = 8,38 €). Si les deux sont écrits, donne les deux.
- Un ticket de caisse ou une facture = UNE seule opération (le total payé), pas une ligne par article. Mets dans la note le nom du magasin et, si utile, 2 ou 3 articles principaux.
- Un ticket de carte (TPE) et le ticket de caisse du même achat = une seule opération.
- Écarte (dans "ecartees", avec la raison) : virements entre les comptes de la même personne, épargne, prélèvement qui paie la carte de crédit (ses achats sont déjà comptés), opérations annulées ou remboursées en entier, soldes et totaux, opérations en attente déjà comptées ailleurs.
- Un remboursement partiel : déduis-le de l'achat concerné et dis-le dans la note.
- Date au format AAAA-MM-JJ. Année absente : celle qui rend la date la plus proche d'aujourd'hui sans la dépasser.
- "cat" : l'identifiant de catégorie le plus probable parmi la liste ci-dessous.
- "moyen" : "carte", "especes", "virement", "cheque" ou "autre" (null si inconnu).
- "note" : texte court en français (moins de 60 caractères), le nom du commerçant lisible (ex. « Carrefour Arue »), sans les codes bancaires.

Catégories de dépenses :
{dep}
Catégories de revenus :
{rev}

Réponds UNIQUEMENT avec un objet JSON, sans texte autour, de cette forme :
{{"operations":[{{"date":"2026-11-23","type":"depense","xpf":15453,"eur":null,"cat":"courses","note":"Carrefour Arue","moyen":"carte"}}],"ecartees":[{{"texte":"Virement vers Livret A 250 €","raison":"épargne"}}],"doutes":["phrase courte"]}}
"doutes" : ce que tu n'as pas pu lire ou ce qui est ambigu (liste vide sinon). N'invente rien : si un document est illisible ou n'est pas un relevé ni un ticket, dis-le dans "doutes"."""


def appel_claude(cle, contenu):
    """Envoie la demande à l'API Claude. Renvoie le texte de la réponse, ou Refus avec un message clair."""
    corps = json.dumps({"model": IA_MODELE, "max_tokens": 16000, "messages": [{"role": "user", "content": contenu}]}).encode("utf-8")
    Connexion = http.client.HTTPSConnection if IA_URL.scheme == "https" else http.client.HTTPConnection
    try:
        c = Connexion(IA_URL.netloc, timeout=180)
        c.request("POST", IA_URL.path, body=corps, headers={"x-api-key": cle, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        r = c.getresponse()
        brut = r.read()
        c.close()
    except (OSError, http.client.HTTPException) as e:
        sys.stderr.write(f"API Claude : {e}\n")
        raise Refus(502, "Claude ne répond pas, réessaie dans un moment")
    try:
        j = json.loads(brut.decode("utf-8"))
    except ValueError:
        j = None
    if r.status != 200:
        msg = ((j or {}).get("error") or {}).get("message") or ""
        sys.stderr.write(f"API Claude {r.status} {msg[:200]}\n")
        if r.status in (401, 403):
            raise Refus(502, "La clé API Claude est refusée : vérifie-la dans Réglages")
        if re.search("credit balance", msg, re.I):
            raise Refus(502, "Plus de crédit sur le compte API Claude : recharge-le sur platform.claude.com")
        if r.status in (429, 529) or r.status >= 500:
            raise Refus(503, "Claude est très demandé en ce moment, réessaie dans une minute")
        raise Refus(502, "Erreur de l'API Claude" + (" : " + msg[:160] if msg else ""))
    return "".join(b.get("text", "") for b in (j or {}).get("content", []) if isinstance(b, dict) and b.get("type") == "text")


def lire_reponse_ia(texte, cats):
    """Vérifie ce que Claude propose et le met au format des opérations du carnet."""
    try:
        data = json.loads(texte[texte.index("{"): texte.rindex("}") + 1])
    except ValueError:
        sys.stderr.write("Réponse illisible : " + texte[:300] + "\n")
        raise Refus(502, "Claude n'a pas renvoyé une liste lisible, réessaie avec un document plus net")
    types_cat = {c["id"]: c.get("type") for c in cats}
    repli = {"depense": "divers" if types_cat.get("divers") == "depense" else next((k for k, t in types_cat.items() if t == "depense"), ""),
             "revenu": "autresrevenus" if types_cat.get("autresrevenus") == "revenu" else next((k for k, t in types_cat.items() if t == "revenu"), "")}
    ops, doutes = [], []
    for o in (data.get("operations") or [])[:300]:
        if not isinstance(o, dict):
            continue
        type_ = o.get("type") if o.get("type") in TYPES else "depense"
        xpf, eur = o.get("xpf"), o.get("eur")
        montant = None
        if isinstance(xpf, (int, float)) and not isinstance(xpf, bool) and xpf > 0:
            montant = round(xpf)
        elif isinstance(eur, (int, float)) and not isinstance(eur, bool) and eur > 0:
            montant = round(eur / PARITE_EUR)
        date = str(o.get("date") or "")
        note = str(o.get("note") or "").strip()[:200]
        if not montant or montant > MONTANT_MAX or not date_correcte(date):
            doutes.append("Ligne laissée de côté (montant ou date illisible) : " + (note or "sans nom"))
            continue
        cat = o.get("cat") if types_cat.get(o.get("cat")) == type_ else repli[type_]
        if not cat:
            continue
        r = {"type": type_, "montant": montant, "date": date, "cat": cat, "note": note}
        if isinstance(eur, (int, float)) and not isinstance(eur, bool) and eur > 0:
            r["eur"] = round(float(eur), 2)
        if o.get("moyen") in MOYENS and type_ == "depense":
            r["moyen"] = o["moyen"]
        ops.append(r)
    ecartees = []
    for e in (data.get("ecartees") or [])[:100]:
        if isinstance(e, dict):
            ecartees.append({"texte": str(e.get("texte") or "")[:160], "raison": str(e.get("raison") or "")[:120]})
    doutes += [str(t)[:300] for t in (data.get("doutes") or []) if isinstance(t, (str, int, float))][:15]
    return {"operations": ops, "ecartees": ecartees, "doutes": doutes}


def manifeste():
    return json.dumps({
        "name": "Budget" + (" (test)" if ENV == "test" else ""),
        "short_name": "Budget" + (" test" if ENV == "test" else ""),
        "lang": "fr",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#F1E7D6",
        "theme_color": "#3A2518",
        "icons": [
            {"src": "icon-180.png", "sizes": "180x180", "type": "image/png"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        ],
    }, ensure_ascii=False).encode("utf-8")


class Gestionnaire(BaseHTTPRequestHandler):
    server_version = "budget"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s %s\n" % (ENV, self.address_string(), fmt % args))

    def _envoyer(self, code, corps, type_, cache="no-cache"):
        etag = None
        if code == 200 and type_.startswith("text/html"):
            # La page porte ses polices (plus rien chez Google) : un téléphone qui l'a déjà ne la retélécharge pas.
            etag = '"' + hashlib.sha256(corps).hexdigest()[:24] + '"'
            if etag in (self.headers.get("If-None-Match") or ""):
                code, corps = 304, b""
        self.send_response(code)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", cache)
        for k, v in ENTETES_SECU.items():
            self.send_header(k, v)
        for c in getattr(self, "_a_poser", []):
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    def _json(self, code, obj):
        self._envoyer(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                      "application/json; charset=utf-8", "no-store")

    def _chemin(self):
        return self.path.split("?", 1)[0].split("#", 1)[0]

    def _compte(self):
        """{email, nom} de la personne connectée."""
        if PORTAIL:                        # seule la session de l'appli compte
            s = self._session()
            return {"email": s["email"], "nom": s.get("nom") or "", "admin": bool(s.get("admin"))}
        # Essai en local (BUDGET_LOCAL=1) : en-têtes Remote-*, ou Tuhiva s'il n'y en a pas.
        email = (self.headers.get("Remote-Email") or "").strip().lower()
        nom = (self.headers.get("Remote-Name") or "").strip()[:60]
        if "@" not in email:
            return {"email": LOCAL_EMAIL, "nom": nom or "Tuhiva", "admin": True}
        groupes = [g.strip() for g in (self.headers.get("Remote-Groups") or "").split(",")]
        return {"email": email, "nom": nom, "admin": "admins" in groupes}

    # ----- connexion par l'appli -----
    def _ip(self):
        loin = self.client_address[0] if self.client_address else ""
        suivi = self.headers.get("X-Forwarded-For")
        if loin in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and suivi:
            return suivi.split(",")[0].strip()[:60]
        return loin

    def _cookies(self):
        r = {}
        for bout in (self.headers.get("Cookie") or "").split(";"):
            k, sep, v = bout.strip().partition("=")
            if sep and k:
                r[k] = v.strip().strip('"')
        return r

    def _poser(self, cookie):
        if not hasattr(self, "_a_poser"):
            self._a_poser = []
        self._a_poser.append(cookie)

    def _ouvrir_session(self, qui):
        jeton = secrets.token_urlsafe(32)
        s = {"email": qui["email"], "nom": qui.get("nom") or "", "admin": bool(qui.get("admin")),
             "exp": time.time() + SESSION_JOURS * 86400}
        with VERROU_SESSIONS:
            for k in [k for k, v in SESSIONS.items() if v["exp"] < time.time()]:
                del SESSIONS[k]
            SESSIONS[empreinte(jeton)] = s
            garder_sessions()
        self._poser(f"{COOKIE}={jeton}; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age={SESSION_JOURS * 86400}")
        return s

    def _fermer_session(self):
        jeton = self._cookies().get(COOKIE)
        if jeton:
            with VERROU_SESSIONS:
                if SESSIONS.pop(empreinte(jeton), None) is not None:
                    garder_sessions()
        self._poser(f"{COOKIE}=; HttpOnly; Secure; Path=/; SameSite=Lax; Max-Age=0")

    def _session(self):
        """La session de la personne connectée, sinon Refus(401). Gardée pour la durée de la requête."""
        if hasattr(self, "_s"):
            return self._s
        cookies = self._cookies()
        jeton = cookies.get(COOKIE)
        s = SESSIONS.get(empreinte(jeton)) if jeton else None
        if s and s["exp"] < time.time():
            s = None
        du_portail = cookies.get(PORTAIL_COOKIE)
        if du_portail:
            # Portail en panne ou en train de redémarrer : la session de l'appli suffit, l'appli reste utilisable.
            qui = None
            try:
                qui = qui_au_portail(du_portail, self._ip())
            except Refus:
                if not s:
                    raise
            if qui == "refus":             # le portail a retiré l'accès à l'appli : la session est fermée
                self._fermer_session()
                raise Refus(401, SANS_ACCES, connexion=True)
            if isinstance(qui, dict):
                if not s or s["email"] != qui["email"]:
                    s = self._ouvrir_session(qui)          # déjà connecté au portail : pas de mot de passe à retaper
                elif s.get("nom") != qui["nom"] or bool(s.get("admin")) != qui["admin"]:
                    with VERROU_SESSIONS:
                        s["nom"], s["admin"] = qui["nom"], qui["admin"]
                        garder_sessions()
        if not s:
            raise Refus(401, "Connexion requise", connexion=True)
        self._s = s
        return s

    def _connexion(self):
        corps, refus = self._corps()
        if refus:
            raise Refus(refus[0], refus[1])
        email = str(corps.get("email") or "").strip().lower()[:200]
        ip = self._ip()
        cle = "ip:" + ip
        if trop_d_essais(cle):
            raise Refus(429, "Trop d'essais : attends un quart d'heure avant de réessayer.")
        if "@" not in email or not corps.get("motDePasse"):
            compter_essai(cle)
            raise Refus(401, MAUVAIS)
        try:
            code, h, texte = appel_portail("POST", "/api/firstfactor", {"X-Forwarded-Host": PORTAIL_HOTE, "X-Forwarded-For": ip},
                                           {"username": email, "password": str(corps["motDePasse"])[:500], "keepMeLoggedIn": True})
        except (OSError, http.client.HTTPException) as e:
            self.log_message("portail : %s", e)
            raise Refus(503, PORTAIL_KO)
        if code in (401, 403):
            compter_essai(cle)
            raise Refus(401, MAUVAIS)
        poses = cookies_poses(h)
        valeur = ""
        for c in poses:
            nom, _, reste = c.partition("=")
            v = reste.split(";", 1)[0].strip().strip('"')
            if nom.strip() == PORTAIL_COOKIE and v:
                valeur = v
        if code != 200 or not cookie_correct(valeur):
            self.log_message("portail : connexion, réponse %s, %d cookie(s)", code, len(poses))
            raise Refus(503, PORTAIL_KO)
        qui = qui_au_portail(valeur, ip, frais=True)
        if qui == "refus":
            raise Refus(403, SANS_ACCES)
        if not qui:
            self.log_message("portail : connexion acceptée mais pas reconnue ensuite")
            raise Refus(503, PORTAIL_KO)
        self._ouvrir_session(qui)
        for c in poses:                    # cookie du portail (domaine tuhiva.fr) : connecté aussi à « Mes applis »
            self._poser(c)
        return self._json(200, {"ok": True, "nom": qui["nom"]})

    def _deconnexion(self):
        """Ferme la session de l'appli et celle du portail (donc de toutes les applis), comme le ferry."""
        valeur = self._cookies().get(PORTAIL_COOKIE) or ""
        self._fermer_session()
        if cookie_correct(valeur):
            VUS.pop(empreinte(valeur), None)
            try:
                _, h, _ = appel_portail("POST", "/api/logout", {"Cookie": f"{PORTAIL_COOKIE}={valeur}", "X-Forwarded-Host": PORTAIL_HOTE}, {})
                for c in cookies_poses(h):
                    self._poser(c)
            except (OSError, http.client.HTTPException) as e:
                self.log_message("portail : %s", e)
        return self._json(200, {"ok": True})

    def _aiguiller(self, suite):
        """En-tête X-Budget exigé pour écrire, connexion et déconnexion, erreurs en clair."""
        self._a_poser = []
        if hasattr(self, "_s"):
            del self._s
        try:
            if self._chemin().startswith("/api/"):
                if self.command not in ("GET", "HEAD") and self.headers.get("X-Budget") != "1":
                    raise Refus(403, "requête refusée")
                if PORTAIL and self.command == "POST" and self._chemin() == "/api/connexion":
                    return self._connexion()
                if PORTAIL and self.command == "POST" and self._chemin() == "/api/deconnexion":
                    return self._deconnexion()
            return suite()
        except Refus as e:
            return self._json(e.code, dict({"erreur": e.message}, **e.plus))

    def do_GET(self):
        self._aiguiller(self._get)

    def do_HEAD(self):
        self._aiguiller(self._get)

    def do_PUT(self):
        self._aiguiller(self._put)

    def do_POST(self):
        self._aiguiller(self._post)

    def do_DELETE(self):
        self._aiguiller(self._delete)

    def _longueur(self, maxi):
        try:
            longueur = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            longueur = -1
        if longueur <= 0 or longueur > maxi:
            raise Refus(413, "taille de requête refusée")
        return longueur

    def _corps(self):
        """Lit le JSON envoyé. Renvoie (objet, None) ou (None, (code, message))."""
        try:
            longueur = self._longueur(TAILLE_MAX)
        except Refus as e:
            return None, (e.code, e.message)
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return None, (415, "JSON attendu")
        try:
            corps = json.loads(self.rfile.read(longueur).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, (400, "JSON illisible")
        if not isinstance(corps, dict):
            return None, (400, "objet attendu")
        return corps, None

    def _corps_json(self):
        corps, refus = self._corps()
        if refus:
            raise Refus(refus[0], refus[1])
        return corps

    # ----- carnets -----
    def _carnets_de(self, moi):
        """Les carnets où entre cette personne : le sien (créé à vide s'il n'existe pas encore), puis les partagés."""
        perso_id = id_perso(moi["email"])
        r = []
        perso = None
        for cid, lu in tous_les_carnets():
            if cid == perso_id:
                perso = {"id": cid, "rev": lu["rev"], "data": lu["data"]}
            elif lu["data"].get("type") == "partage" and moi["email"] in (lu["data"].get("membres") or []):
                r.append({"id": cid, "rev": lu["rev"], "data": lu["data"]})
        if not perso:
            perso = {"id": perso_id, "rev": 0, "data": carnet_neuf("perso", "Mon budget", moi["email"], moi["nom"])}
        r.sort(key=lambda c: (c["data"].get("nom") or "").lower())
        return [perso] + r

    def _carnet_autorise(self, cid, moi):
        """(rev, data) d'un carnet où entre cette personne, sinon Refus(404)."""
        if not isinstance(cid, str) or not ID_CARNET.match(cid):
            raise Refus(404, "carnet introuvable")
        lu = lire(cid)
        if lu is None and cid == id_perso(moi["email"]):
            return 0, carnet_neuf("perso", "Mon budget", moi["email"], moi["nom"])
        if lu is None or not isinstance(lu.get("data"), dict):
            raise Refus(404, "carnet introuvable")
        d = lu["data"]
        if cid == id_perso(moi["email"]) or (d.get("type") == "partage" and moi["email"] in (d.get("membres") or [])):
            return lu["rev"], d
        raise Refus(404, "carnet introuvable")

    def _get(self):
        chemin = self._chemin()
        if chemin == "/api/data":
            moi = self._compte()
            with VERROU:
                try:
                    carnets = self._carnets_de(moi)
                except OSError as e:
                    self.log_message("lecture impossible : %s", e)
                    return self._json(500, {"erreur": "lecture des données impossible"})
            return self._json(200, {"env": ENV, "connexion": "appli" if PORTAIL else "local", "moi": moi, "carnets": carnets,
                                    "ia": bool(cle_ia())})
        if chemin == "/api/admin/ia":
            moi = self._compte()
            if not moi.get("admin"):
                return self._json(403, {"erreur": "réservé aux administrateurs"})
            k = cle_ia()
            return self._json(200, {"active": bool(k), "fin": ("…" + k[-4:]) if k else "", "variable": bool(os.environ.get("ANTHROPIC_API_KEY")), "modele": IA_MODELE})
        m = re.fullmatch(r"/api/photo/([a-z0-9]+)/([0-9a-f]{32})\.jpg", chemin)
        if m:
            moi = self._compte()
            with VERROU:
                self._carnet_autorise(m.group(1), moi)
            f = PHOTOS / m.group(1) / f"{m.group(2)}.jpg"
            if not f.is_file():
                return self._json(404, {"erreur": "photo introuvable"})
            return self._envoyer(200, f.read_bytes(), "image/jpeg", "private, max-age=31536000, immutable")
        if chemin == "/api/sante":
            return self._json(200, {"ok": True, "env": ENV, "connexion": "appli" if PORTAIL else "local"})
        if chemin in ("/", "/index.html"):
            html = (STATIC / "index.html").read_text(encoding="utf-8")
            if ENV == "test":
                html = html.replace('content="Budget"', 'content="Budget test"', 1)
                html = html.replace('content="#3A2518">', 'content="#FFEFC7">', 1)
            return self._envoyer(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if chemin == "/manifest.webmanifest":
            return self._envoyer(200, manifeste(), "application/manifest+json; charset=utf-8")
        if chemin in ("/icon-180.png", "/icon-512.png", "/favicon.ico"):
            base = "icon-180" if chemin == "/favicon.ico" else chemin[1:-4]
            fichier_icone = STATIC / f"{base}-test.png" if ENV == "test" else STATIC / f"{base}.png"
            if not fichier_icone.exists():
                fichier_icone = STATIC / f"{base}.png"
            if fichier_icone.exists():
                return self._envoyer(200, fichier_icone.read_bytes(), "image/png", "public, max-age=86400")
        return self._json(404, {"erreur": "introuvable"})

    def _put(self):
        """Enregistre un carnet entier (PUT /api/carnets/<id> avec {rev, data})."""
        if self._chemin() == "/api/admin/ia":
            moi = self._compte()
            if not moi.get("admin"):
                return self._json(403, {"erreur": "réservé aux administrateurs"})
            k = str(self._corps_json().get("cle") or "").strip()
            if not CLE_API.match(k):
                return self._json(400, {"erreur": "Ça ne ressemble pas à une clé API Claude (elle commence par sk-ant-)"})
            with VERROU:
                c = lire_config()
                c["anthropicKey"] = k
                ecrire_config(c)
            return self._json(200, {"active": True, "fin": "…" + k[-4:]})
        m = re.fullmatch(r"/api/carnets/([a-z0-9]+)", self._chemin())
        if not m:
            return self._json(404, {"erreur": "introuvable"})
        moi = self._compte()
        corps = self._corps_json()
        if not isinstance(corps.get("rev"), int) or isinstance(corps.get("rev"), bool):
            return self._json(400, {"erreur": "« rev » manquant"})
        data = corps.get("data")
        if not isinstance(data, dict):
            return self._json(400, {"erreur": "carnet manquant"})
        cid = m.group(1)
        with VERROU:
            try:
                rev, avant = self._carnet_autorise(cid, moi)
            except (OSError, ValueError) as e:
                self.log_message("lecture impossible : %s", e)
                return self._json(500, {"erreur": "lecture des données impossible"})
            if corps["rev"] != rev:
                return self._json(409, {"erreur": "modifié ailleurs", "rev": rev})
            # Ce que seul le créateur d'un carnet partagé peut changer : nom, membres. Le reste est gardé tel quel.
            data = dict(data)
            data["version"] = 1
            data["type"] = avant.get("type", "perso")
            data["proprietaire"] = avant.get("proprietaire", moi["email"])
            if data["type"] == "perso":
                data["membres"] = [moi["email"]]
            elif moi["email"] == data["proprietaire"]:
                if not isinstance(data.get("membres"), list) or any(not isinstance(x, str) for x in data["membres"]):
                    return self._json(400, {"erreur": "membres invalides"})
                data["membres"] = nettoyer_membres(data["membres"], data["proprietaire"])
            else:
                data["membres"] = avant.get("membres", [])
                data["nom"] = avant.get("nom", "")
            noms = {k: v for k, v in (avant.get("noms") or {}).items() if k in data["membres"]}
            if moi["nom"]:
                noms[moi["email"]] = moi["nom"]
            data["noms"] = noms
            probleme = valide(data)
            if probleme:
                return self._json(400, {"erreur": probleme})
            nouvelle = rev + 1
            data = ranger(data)
            try:
                ecrire(cid, nouvelle, data)
            except OSError as e:
                self.log_message("écriture impossible : %s", e)
                return self._json(500, {"erreur": "écriture des données impossible"})
            nettoyer_photos(cid, data)
        return self._json(200, {"rev": nouvelle, "data": data})

    def _post(self):
        chemin = self._chemin()
        moi = self._compte()
        if chemin == "/api/carnets":
            # Nouveau carnet partagé
            corps = self._corps_json()
            nom = str(corps.get("nom") or "").strip()[:40]
            if not nom:
                return self._json(400, {"erreur": "donne un nom au carnet"})
            membres = corps.get("membres") or []
            if not isinstance(membres, list) or any(not isinstance(x, str) or not EMAIL.match(x.strip()) for x in membres) or len(membres) > 19:
                return self._json(400, {"erreur": "une adresse e-mail n'est pas correcte"})
            with VERROU:
                miens = [1 for _, lu in tous_les_carnets() if lu["data"].get("type") == "partage" and lu["data"].get("proprietaire") == moi["email"]]
                if len(miens) >= CARNETS_MAX:
                    return self._json(400, {"erreur": f"tu as déjà {CARNETS_MAX} carnets partagés"})
                cid = "c" + secrets.token_hex(8)
                data = carnet_neuf("partage", nom, moi["email"], moi["nom"], nettoyer_membres(membres, moi["email"]))
                try:
                    ecrire(cid, 1, ranger(data))
                except OSError as e:
                    self.log_message("écriture impossible : %s", e)
                    return self._json(500, {"erreur": "écriture des données impossible"})
            return self._json(200, {"id": cid, "rev": 1, "data": data})
        m = re.fullmatch(r"/api/carnets/([a-z0-9]+)/quitter", chemin)
        if m:
            cid = m.group(1)
            with VERROU:
                rev, d = self._carnet_autorise(cid, moi)
                if d.get("type") != "partage" or d.get("proprietaire") == moi["email"]:
                    return self._json(400, {"erreur": "tu ne peux pas quitter ce carnet"})
                d = dict(d)
                d["membres"] = [x for x in d.get("membres", []) if x != moi["email"]]
                d["noms"] = {k: v for k, v in (d.get("noms") or {}).items() if k != moi["email"]}
                ecrire(cid, rev + 1, ranger(d))
            return self._json(200, {"ok": True})
        if chemin == "/api/import":
            return self._importer(moi)
        m = re.fullmatch(r"/api/photo", chemin)
        if m:
            cid = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("carnet", [""])[0]
            with VERROU:
                self._carnet_autorise(cid, moi)
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "image/jpeg":
                return self._json(415, {"erreur": "photo JPEG attendue"})
            contenu = self.rfile.read(self._longueur(PHOTO_MAX))
            if contenu[:3] != b"\xff\xd8\xff":
                return self._json(400, {"erreur": "ce n'est pas une photo JPEG"})
            pid = secrets.token_hex(16)
            dossier = PHOTOS / cid
            dossier.mkdir(parents=True, exist_ok=True)
            (dossier / f"{pid}.jpg").write_bytes(contenu)
            return self._json(200, {"photo": pid})
        return self._json(404, {"erreur": "introuvable"})

    def _importer(self, moi):
        """Lit des relevés ou des tickets avec Claude : {carnet, fichiers:[{type, data base64}]} → opérations proposées."""
        cle = cle_ia()
        if not cle:
            return self._json(503, {"erreur": "La lecture des documents n'est pas encore réglée : un administrateur doit saisir la clé API Claude dans Réglages"})
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._json(415, {"erreur": "JSON attendu"})
        try:
            corps = json.loads(self.rfile.read(self._longueur(IA_TAILLE)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"erreur": "JSON illisible"})
        if not isinstance(corps, dict):
            return self._json(400, {"erreur": "objet attendu"})
        with VERROU:
            _, d = self._carnet_autorise(corps.get("carnet"), moi)
        fichiers = corps.get("fichiers")
        if not isinstance(fichiers, list) or not 1 <= len(fichiers) <= IA_FICHIERS:
            return self._json(400, {"erreur": f"de 1 à {IA_FICHIERS} documents à la fois"})
        contenu = []
        for f in fichiers:
            if not isinstance(f, dict) or not isinstance(f.get("data"), str):
                return self._json(400, {"erreur": "document illisible"})
            t = f.get("type")
            if t == "application/pdf":
                contenu.append({"type": "document", "source": {"type": "base64", "media_type": t, "data": f["data"]}})
            elif t in ("image/jpeg", "image/png", "image/webp"):
                contenu.append({"type": "image", "source": {"type": "base64", "media_type": t, "data": f["data"]}})
            else:
                return self._json(415, {"erreur": "seulement des PDF et des photos"})
        jour = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-10))).strftime("%Y-%m-%d")
        with VERROU_IA:
            n = IA_COMPTE.get((moi["email"], jour), 0)
            if n >= IA_PAR_JOUR:
                return self._json(429, {"erreur": f"{IA_PAR_JOUR} lectures par jour au maximum : réessaie demain"})
            IA_COMPTE[(moi["email"], jour)] = n + 1
            for k in [k for k in IA_COMPTE if k[1] != jour]:
                del IA_COMPTE[k]
        cats = [c for c in d.get("categories", []) if isinstance(c, dict) and c.get("id")]
        contenu.append({"type": "text", "text": consigne_ia(cats, jour)})
        texte = appel_claude(cle, contenu)
        return self._json(200, lire_reponse_ia(texte, cats))

    def _delete(self):
        """Supprime un carnet partagé (son créateur seulement). Il est gardé dans supprimes/, pas effacé."""
        if self._chemin() == "/api/admin/ia":
            moi = self._compte()
            if not moi.get("admin"):
                return self._json(403, {"erreur": "réservé aux administrateurs"})
            with VERROU:
                c = lire_config()
                c.pop("anthropicKey", None)
                ecrire_config(c)
            return self._json(200, {"ok": True})
        m = re.fullmatch(r"/api/carnets/([a-z0-9]+)", self._chemin())
        if not m:
            return self._json(404, {"erreur": "introuvable"})
        moi = self._compte()
        cid = m.group(1)
        with VERROU:
            _, d = self._carnet_autorise(cid, moi)
            if d.get("type") != "partage" or d.get("proprietaire") != moi["email"]:
                return self._json(403, {"erreur": "seul le créateur d'un carnet partagé peut le supprimer"})
            SUPPRIMES.mkdir(parents=True, exist_ok=True)
            horodatage = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
            os.replace(fichier(cid), SUPPRIMES / f"{cid}-{horodatage}.json")
            if (PHOTOS / cid).is_dir():
                shutil.move(str(PHOTOS / cid), str(SUPPRIMES / f"{cid}-{horodatage}-photos"))
        return self._json(200, {"ok": True})


def main():
    if not PORTAIL and not LOCAL:
        sys.exit("Budget : BUDGET_PORTAIL n'est pas réglé. Sur le VPS, l'appli doit vérifier les comptes avec le portail "
                 "(voir budget.sh). Pour un essai sur un ordinateur : BUDGET_LOCAL=1.")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if PORTAIL:
        charger_sessions()
    serveur = ThreadingHTTPServer((HOST, PORT), Gestionnaire)
    serveur.daemon_threads = True
    print(f"Budget [{ENV}] sur http://{HOST}:{PORT}  données : {DATA_DIR}  connexion : "
          + (f"par l'appli (portail {PORTAIL}, adresse {HOTE})" if PORTAIL else "essai local, sans portail"), flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
