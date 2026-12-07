#!/usr/bin/env python3
"""Vérifications avant chaque mise en ligne (lancées par deploy/budget-update.sh, en utilisateur budget).

Affiche « Vérifications OK » si tout va bien, sinon la liste des problèmes (code de sortie 1).
"""
import http.server
import json
import os
import py_compile
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(RACINE, "app")
SERVEUR = os.path.join(APP, "server.py")
FICHIERS = ["index.html", "server.py", "icon-180.png", "icon-512.png", "icon-180-test.png", "icon-512-test.png"]
problemes = []


def verifier(cond, msg):
    if not cond:
        problemes.append(msg)


TUHIVA = {"Remote-User": "tuhiva", "Remote-Email": "tuhiva@msn.com", "Remote-Name": "Tuhiva", "Remote-Groups": "admins,budget"}
NAEA = {"Remote-User": "naea", "Remote-Email": "naea@exemple.pf", "Remote-Name": "Naea", "Remote-Groups": "budget"}
TEVA = {"Remote-User": "teva", "Remote-Email": "teva@exemple.pf", "Remote-Name": "Teva", "Remote-Groups": "budget"}
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 2000 + b"\xff\xd9"


def appel(port, chemin, methode="GET", corps=None, entetes=None, cookies=None, ecriture=True, brut=None, type_=None):
    """Renvoie (code, corps, cookies posés {nom: valeur}, lignes Set-Cookie)."""
    data = json.dumps(corps).encode() if corps is not None else brut
    h = {}
    if data is not None:
        h["Content-Type"] = type_ or "application/json"
        if ecriture:
            h["X-Budget"] = "1"
    elif ecriture and methode not in ("GET", "HEAD"):
        h["X-Budget"] = "1"
    h.update(entetes or {})
    if cookies:
        h["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=data, method=methode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            code, texte, poses = r.status, r.read(), r.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        code, texte, poses = e.code, e.read(), e.headers.get_all("Set-Cookie") or []
    recus = {}
    for c in poses:
        k, _, reste = c.partition("=")
        recus[k.strip()] = reste.split(";", 1)[0]
    return code, texte, recus, poses


def port_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def lancer(env):
    proc = subprocess.Popen([sys.executable, SERVEUR], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port = int(env["BUDGET_PORT"])
    for _ in range(50):
        try:
            if appel(port, "/api/sante")[0] == 200:
                return proc, True
        except OSError:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    return proc, False


def arreter(proc):
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()


def base_env(env, donnees, **plus):
    e = dict(os.environ, BUDGET_ENV=env, BUDGET_PORT=str(port_libre()), BUDGET_HOST="127.0.0.1",
             BUDGET_STATIC_DIR=APP, BUDGET_DATA_DIR=donnees)
    for k in ("BUDGET_PORTAIL", "BUDGET_LOCAL"):
        e.pop(k, None)
    e.update(plus)
    return e


def donnees_de(port, entetes=None, cookies=None):
    code, corps, _, _ = appel(port, "/api/data", entetes=entetes, cookies=cookies)
    return code, (json.loads(corps) if code == 200 else {})


# 1. Fichiers présents
for f in FICHIERS:
    verifier(os.path.isfile(os.path.join(APP, f)), f"fichier manquant : app/{f}")

# 2. Le serveur Python se compile
with tempfile.TemporaryDirectory() as tmp:
    try:
        py_compile.compile(SERVEUR, cfile=os.path.join(tmp, "s.pyc"), doraise=True)
    except py_compile.PyCompileError as e:
        problemes.append(f"server.py ne se compile pas : {e.msg}")

# 3. La page : un seul script, JavaScript valide (si node est installé), les mêmes catégories de départ que le serveur
html = open(os.path.join(APP, "index.html"), encoding="utf-8").read()
serveur_txt = open(SERVEUR, encoding="utf-8").read()
scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
verifier(len(scripts) == 1, "index.html doit contenir un seul bloc <script>")
cats_page = re.findall(r"\['([a-z]+)', '([^']+)', '(#[0-9A-Fa-f]{6})', '(depense|revenu)'\]", html)
cats_serveur = re.findall(r'\("([a-z]+)", "([^"]+)", "(#[0-9A-Fa-f]{6})", "(depense|revenu)"\)', serveur_txt)
verifier(cats_page and cats_page == cats_serveur, "les catégories de départ de la page et du serveur ne sont pas les mêmes")
ids = re.findall(r'\sid="([^"]+)"', html)
verifier(len(ids) == len(set(ids)), "deux éléments de la page ont le même id : " + ", ".join(sorted({i for i in ids if ids.count(i) > 1})))
verifier("@msn.com" not in html, "la page contient une adresse e-mail : elle se lit sans connexion")
verifier("ecran-connexion" in html and "X-Budget" in html, "écran de connexion introuvable dans index.html")
if scripts and shutil.which("node"):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(scripts[0])
        js = f.name
    r = subprocess.run(["node", "--check", js], capture_output=True, text=True)
    os.unlink(js)
    verifier(r.returncode == 0, "erreur dans le JavaScript de index.html :\n" + (r.stderr or "")[-800:])

# 4. Sans portail et sans BUDGET_LOCAL, le serveur refuse de démarrer (personne ne doit entrer sans mot de passe)
donnees = tempfile.mkdtemp(prefix="budget-check-")
try:
    r = subprocess.run([sys.executable, SERVEUR], env=base_env("prod", donnees), capture_output=True, text=True, timeout=10)
    verifier(r.returncode != 0, "le serveur démarre sans portail de comptes")
except subprocess.TimeoutExpired:
    problemes.append("le serveur démarre sans portail de comptes")
finally:
    shutil.rmtree(donnees, ignore_errors=True)


def exemple(base):
    d = json.loads(json.dumps(base))
    d["operations"] = [
        {"id": "o1", "type": "depense", "montant": 12500, "date": "2026-12-03", "cat": "courses", "note": "Carrefour", "moyen": "carte",
         "par": "tuhiva@msn.com"},
        {"id": "o2", "type": "revenu", "montant": 350000, "date": "2026-12-01", "cat": "salaire"},
        {"id": "o3", "type": "depense", "montant": 80000, "date": "2026-12-05", "cat": "logement", "rec": "r1", "mois": "2026-12"},
    ]
    d["recurrentes"] = [{"id": "r1", "type": "depense", "montant": 80000, "cat": "logement", "jour": 5, "debut": "2026-12", "note": "Loyer",
                         "moyen": "virement", "sautes": []}]
    d["categories"][1]["plafond"] = 60000
    d["objectifs"] = [{"id": "e1", "nom": "Voyage", "cible": 300000, "echeance": "2027-07", "couleur": "#2F5D6B",
                       "versements": [{"id": "v1", "date": "2026-12-04", "montant": 20000, "par": "tuhiva@msn.com"},
                                      {"id": "v2", "date": "2026-12-06", "montant": -5000}]}]
    d["remboursements"] = [{"id": "b1", "de": "naea@exemple.pf", "a": "tuhiva@msn.com", "montant": 6000, "date": "2026-12-06"}]
    return d


# 5. Essai local (BUDGET_LOCAL=1, comptes dans les en-têtes Remote-*) : carnets, conflits, carnets partagés, photos
for env in ("prod", "test"):
    donnees = tempfile.mkdtemp(prefix="budget-check-")
    e = base_env(env, donnees, BUDGET_LOCAL="1")
    port = int(e["BUDGET_PORT"])
    proc, pret = lancer(e)
    try:
        verifier(pret, f"[{env}] le serveur ne démarre pas")
        if not pret:
            continue
        x = f"[{env}] "
        code, corps, _, _ = appel(port, "/")
        verifier(code == 200 and "Budget".encode() in corps, x + "la page ne s'affiche pas")
        if env == "test":
            verifier(b'content="Budget test"' in corps and b"#FFEFC7" in corps, x + "le nom ou la couleur de l'appli de test ne sont pas appliqués")
        code, j = donnees_de(port, TUHIVA)
        carnets = j.get("carnets") or []
        verifier(code == 200 and j.get("env") == env and j.get("moi", {}).get("email") == "tuhiva@msn.com" and len(carnets) == 1
                 and carnets[0]["rev"] == 0 and carnets[0]["data"]["type"] == "perso" and len(carnets[0]["data"]["categories"]) == 15,
                 x + f"/api/data au premier démarrage : {j}")
        if not carnets:
            continue
        perso = carnets[0]["id"]
        donnee = exemple(carnets[0]["data"])
        code, _, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 0, "data": donnee}, TUHIVA, ecriture=False)
        verifier(code == 403, x + f"écriture acceptée sans l'en-tête X-Budget ({code})")
        code, corps, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 0, "data": donnee}, TUHIVA)
        verifier(code == 200 and json.loads(corps).get("rev") == 1, x + f"enregistrement refusé ({code} {corps[:300]!r})")
        code, _, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 0, "data": donnee}, TUHIVA)
        verifier(code == 409, x + f"une modification faite ailleurs n'est pas détectée ({code})")

        def faux(modif):
            d = json.loads(json.dumps(donnee))
            modif(d)
            return d
        for d, quoi in ((faux(lambda d: d["operations"][0].update(date="2026-02-30")), "date impossible"),
                        (faux(lambda d: d["operations"][0].update(montant=-5)), "montant négatif"),
                        (faux(lambda d: d["operations"][0].update(montant=12.5)), "montant à virgule"),
                        (faux(lambda d: d["operations"][0].update(cat="salaire")), "dépense dans une catégorie de revenus"),
                        (faux(lambda d: d["operations"][0].update(cat="inconnue")), "catégorie inconnue"),
                        (faux(lambda d: d["operations"][0].update(moyen="bitcoin")), "moyen inconnu"),
                        (faux(lambda d: d["operations"][0].update(photo="../../etc/passwd")), "photo dangereuse"),
                        (faux(lambda d: d["operations"].append(dict(d["operations"][0]))), "deux fois le même identifiant"),
                        (faux(lambda d: d["operations"][0].update(autre=1)), "champ inconnu"),
                        (faux(lambda d: d["recurrentes"][0].update(jour=32)), "jour 32"),
                        (faux(lambda d: d["categories"][0].update(couleur="rouge")), "couleur invalide"),
                        (faux(lambda d: d.update(nom="")), "nom vide"),
                        (faux(lambda d: d["objectifs"][0].update(cible=0)), "objectif à 0"),
                        (faux(lambda d: d["objectifs"][0].update(echeance="juillet")), "échéance invalide"),
                        (faux(lambda d: d["objectifs"][0]["versements"][0].update(montant=0)), "versement nul"),
                        (faux(lambda d: d["objectifs"][0]["versements"][0].update(date="2026-13-01")), "versement mal daté"),
                        (faux(lambda d: d["remboursements"][0].update(a="naea@exemple.pf")), "remboursement à soi-même"),
                        (faux(lambda d: d["remboursements"][0].update(montant=-1)), "remboursement négatif")):
            code, _, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 1, "data": d}, TUHIVA)
            verifier(code == 400, x + f"des données invalides sont acceptées ({quoi}, {code})")
        code, j = donnees_de(port, TUHIVA)
        relu = j["carnets"][0]["data"]
        verifier(j["carnets"][0]["rev"] == 1 and [o["id"] for o in relu["operations"]] == ["o2", "o1", "o3"]
                 and relu["categories"][1].get("plafond") == 60000 and relu.get("objectifs", [{}])[0].get("cible") == 300000
                 and len(relu["objectifs"][0]["versements"]) == 2 and relu.get("remboursements", [{}])[0].get("montant") == 6000, x + f"les données relues ne sont pas les bonnes : {relu}")
        # Un autre compte ne voit pas le carnet de Tuhiva et ne peut pas l'écrire
        code, j = donnees_de(port, NAEA)
        verifier(code == 200 and len(j["carnets"]) == 1 and j["carnets"][0]["id"] != perso and "Carrefour" not in json.dumps(j),
                 x + "un proche voit le carnet perso de Tuhiva")
        code, _, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 1, "data": donnee}, NAEA)
        verifier(code == 404, x + f"un proche peut écrire dans le carnet perso de Tuhiva ({code})")
        # Changer type ou propriétaire de son carnet perso n'a pas d'effet
        d = json.loads(json.dumps(relu))
        d.update(type="partage", membres=["tuhiva@msn.com", "naea@exemple.pf"], proprietaire="naea@exemple.pf")
        code, _, _, _ = appel(port, f"/api/carnets/{perso}", "PUT", {"rev": 1, "data": d}, TUHIVA)
        code2, j = donnees_de(port, NAEA)
        verifier(code == 200 and len(j["carnets"]) == 1, x + "un carnet perso peut être partagé en changeant son type")
        # Carnet partagé
        code, corps, _, _ = appel(port, "/api/carnets", "POST", {"nom": "La maison", "membres": ["Naea@Exemple.pf"]}, TUHIVA)
        c = json.loads(corps)
        verifier(code == 200 and c.get("id", "").startswith("c") and c["data"]["membres"] == ["tuhiva@msn.com", "naea@exemple.pf"]
                 and not any(k["id"] == "maman" for k in c["data"]["categories"]), x + f"création d'un carnet partagé ({code} {corps[:200]!r})")
        cid = c.get("id", "x")
        code, j = donnees_de(port, NAEA)
        partages = [k for k in j.get("carnets", []) if k["id"] == cid]
        verifier(len(partages) == 1, x + "un membre ne voit pas le carnet partagé")
        code, j = donnees_de(port, TEVA)
        verifier(not [k for k in j.get("carnets", []) if k["id"] == cid], x + "un non-membre voit le carnet partagé")
        if partages:
            d = json.loads(json.dumps(partages[0]["data"]))
            d["operations"] = [{"id": "n1", "type": "depense", "montant": 4000, "date": "2026-12-02", "cat": "courses", "par": "naea@exemple.pf"}]
            d["nom"] = "Renommé par Naea"
            d["membres"] = ["naea@exemple.pf", "teva@exemple.pf"]
            code, corps, _, _ = appel(port, f"/api/carnets/{cid}", "PUT", {"rev": partages[0]["rev"], "data": d}, NAEA)
            r = json.loads(corps)
            verifier(code == 200 and r["data"]["nom"] == "La maison" and r["data"]["membres"] == ["tuhiva@msn.com", "naea@exemple.pf"]
                     and r["data"]["noms"].get("naea@exemple.pf") == "Naea" and len(r["data"]["operations"]) == 1,
                     x + f"un membre peut changer le nom ou les membres, ou ne peut pas noter de dépense ({code} {corps[:300]!r})")
            code, _, _, _ = appel(port, f"/api/carnets/{cid}", "DELETE", entetes=NAEA)
            verifier(code == 403, x + f"un membre peut supprimer le carnet partagé ({code})")
            # Photos : envoyées par un membre, lisibles par les membres seulement
            code, corps, _, _ = appel(port, f"/api/photo?carnet={cid}", "POST", entetes=NAEA, brut=JPEG, type_="image/jpeg")
            pid = json.loads(corps).get("photo", "") if code == 200 else ""
            verifier(code == 200 and re.fullmatch(r"[0-9a-f]{32}", pid), x + f"envoi d'une photo refusé ({code} {corps[:200]!r})")
            code, corps, _, _ = appel(port, f"/api/photo/{cid}/{pid}.jpg", entetes=TUHIVA)
            verifier(code == 200 and corps == JPEG, x + f"un membre ne voit pas la photo ({code})")
            code, _, _, _ = appel(port, f"/api/photo/{cid}/{pid}.jpg", entetes=TEVA)
            verifier(code == 404, x + f"un non-membre voit la photo ({code})")
            code, _, _, _ = appel(port, f"/api/photo?carnet={cid}", "POST", entetes=TEVA, brut=JPEG, type_="image/jpeg")
            verifier(code == 404, x + f"un non-membre peut envoyer une photo ({code})")
            code, _, _, _ = appel(port, f"/api/photo?carnet={cid}", "POST", entetes=NAEA, brut=b"<script>", type_="image/jpeg")
            verifier(code == 400, x + f"un fichier qui n'est pas une photo est accepté ({code})")
            # Le membre quitte, le créateur supprime
            code, _, _, _ = appel(port, f"/api/carnets/{cid}/quitter", "POST", {}, NAEA)
            code2, j = donnees_de(port, NAEA)
            verifier(code == 200 and not [k for k in j.get("carnets", []) if k["id"] == cid], x + f"« Quitter ce carnet » ne marche pas ({code})")
            code, _, _, _ = appel(port, f"/api/carnets/{cid}", "DELETE", entetes=TUHIVA)
            code2, j = donnees_de(port, TUHIVA)
            verifier(code == 200 and len(j["carnets"]) == 1 and os.listdir(os.path.join(donnees, "supprimes")),
                     x + f"suppression du carnet partagé ({code})")
        verifier(os.listdir(os.path.join(donnees, "sauvegardes")), x + "pas de sauvegarde créée")
        code, _, _, _ = appel(port, "/server.py")
        verifier(code == 404, x + "le code du serveur est lisible depuis le navigateur")
        code, _, _, _ = appel(port, "/api/photo/../carnets/x.jpg")
        verifier(code == 404, x + "un chemin avec « .. » est accepté")
        code, corps, _, _ = appel(port, "/manifest.webmanifest")
        verifier(code == 200 and json.loads(corps).get("name"), x + "manifeste absent")
        code, corps, _, _ = appel(port, "/icon-180.png")
        verifier(code == 200 and corps[:4] == b"\x89PNG", x + "icône absente")
    finally:
        arreter(proc)
        shutil.rmtree(donnees, ignore_errors=True)

# 6. Connexion par l'appli (BUDGET_PORTAIL) : face à un faux portail de comptes
COMPTES = {"tuhiva@msn.com": ("mdp-tuhiva", "Tuhiva", "admins,budget,pret"), "naea@exemple.pf": ("mdp-naea", "Naea Chérie", "budget"),
           "maman@exemple.pf": ("mdp-maman", "Maman", "pret")}
JETONS = {}
RETIRES = set()


class FauxPortail(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _rep(self, code, corps=b"{}", entetes=()):
        self.send_response(code)
        for k, v in entetes:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def _jeton(self):
        for bout in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = bout.strip().partition("=")
            if k == "authelia_session":
                return v
        return ""

    def do_POST(self):
        corps = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        if self.path == "/api/firstfactor":
            c = COMPTES.get(corps.get("username"))
            if not c or c[0] != corps.get("password"):
                return self._rep(401)
            j = "jeton" + str(len(JETONS) + 1) + "abc"
            JETONS[j] = corps["username"]
            return self._rep(200, entetes=[("Set-Cookie", f"authelia_session={j}; Domain=tuhiva.fr; Path=/; HttpOnly; Secure")])
        if self.path == "/api/logout":
            JETONS.pop(self._jeton(), None)
            return self._rep(200, entetes=[("Set-Cookie", "authelia_session=; Domain=tuhiva.fr; Path=/; Max-Age=0")])
        self._rep(404)

    def do_GET(self):
        if self.path != "/api/authz/forward-auth":
            return self._rep(404)
        email = JETONS.get(self._jeton())
        if not email:
            return self._rep(401)
        _, nom, groupes = COMPTES[email]
        if "budget" not in groupes.split(",") or email in RETIRES or self.headers.get("X-Forwarded-Host") != "budget-essai.exemple.pf":
            return self._rep(403)
        self._rep(200, entetes=[("Remote-User", email.split("@")[0]), ("Remote-Email", email),
                                ("Remote-Name", nom.encode("utf-8").decode("latin-1")), ("Remote-Groups", groupes)])


faux = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FauxPortail)
threading.Thread(target=faux.serve_forever, daemon=True).start()
donnees = tempfile.mkdtemp(prefix="budget-check-")
env_portail = base_env("prod", donnees, BUDGET_PORTAIL=f"http://127.0.0.1:{faux.server_address[1]}",
                       BUDGET_HOTE="budget-essai.exemple.pf", BUDGET_PORTAIL_CACHE="0")
port = int(env_portail["BUDGET_PORT"])
proc, pret = lancer(env_portail)
try:
    verifier(pret, "[connexion] le serveur ne démarre pas avec BUDGET_PORTAIL")
    if pret:
        e = "[connexion] "
        code, corps, _, _ = appel(port, "/api/sante")
        verifier(json.loads(corps).get("connexion") == "appli", e + "/api/sante ne dit pas que l'appli vérifie la connexion")
        code, corps, _, _ = appel(port, "/")
        verifier(code == 200 and b"ecran-connexion" in corps, e + "la page (écran de connexion) ne s'affiche pas sans compte")
        code, corps, _, _ = appel(port, "/api/data")
        verifier(code == 401 and json.loads(corps).get("connexion") is True, e + f"les carnets sont lisibles sans connexion ({code})")
        code, _, _, _ = appel(port, "/api/data", entetes=TUHIVA)
        verifier(code == 401, e + f"de faux en-têtes Remote-* suffisent pour entrer ({code})")
        code, _, _, _ = appel(port, "/api/carnets", "POST", {"nom": "x"}, TUHIVA)
        verifier(code in (401, 403), e + f"écriture possible sans connexion ({code})")
        code, _, recus, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@msn.com", "motDePasse": "faux"})
        verifier(code == 401 and "bg" not in recus, e + f"un mauvais mot de passe n'est pas refusé ({code})")
        code, _, recus, _ = appel(port, "/api/connexion", "POST", {"email": "maman@exemple.pf", "motDePasse": "mdp-maman"})
        verifier(code == 403 and "bg" not in recus, e + f"un compte sans accès à Budget peut entrer ({code})")
        code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@msn.com", "motDePasse": "mdp-tuhiva"}, ecriture=False)
        verifier(code == 403, e + f"connexion acceptée sans l'en-tête X-Budget ({code})")
        code, _, t, poses = appel(port, "/api/connexion", "POST", {"email": "Tuhiva@MSN.com", "motDePasse": "mdp-tuhiva"})
        verifier(code == 200 and t.get("bg") and t.get("authelia_session"), e + f"Tuhiva ne peut pas se connecter ({code})")
        verifier(any(c.startswith("bg=") and "HttpOnly" in c and "Secure" in c and "SameSite=Lax" in c for c in poses),
                 e + "le cookie de session n'est pas protégé (HttpOnly, Secure, SameSite)")
        code, d = donnees_de(port, cookies={"bg": t.get("bg", "")})
        verifier(code == 200 and {k: (d.get("moi") or {}).get(k) for k in ("email", "nom")} == {"email": "tuhiva@msn.com", "nom": "Tuhiva"} and d.get("connexion") == "appli",
                 e + f"Tuhiva connecté n'a pas ses carnets ({code})")
        if code == 200:
            cid = d["carnets"][0]["id"]
            code, _, _, _ = appel(port, f"/api/carnets/{cid}", "PUT", {"rev": 0, "data": exemple(d["carnets"][0]["data"])}, cookies={"bg": t.get("bg", "")})
            verifier(code == 200, e + f"Tuhiva connecté ne peut pas enregistrer ({code})")
        code, _, n, _ = appel(port, "/api/connexion", "POST", {"email": "naea@exemple.pf", "motDePasse": "mdp-naea"})
        code2, d = donnees_de(port, cookies={"bg": n.get("bg", "")})
        verifier(code == 200 and code2 == 200 and d.get("moi", {}).get("nom") == "Naea Chérie" and "Carrefour" not in json.dumps(d),
                 e + "un proche connecté n'a pas son propre carnet")
        # déjà connecté au portail (cookie du portail seul) : pas de mot de passe à retaper
        code, _, auto, _ = appel(port, "/api/data", cookies={"authelia_session": n.get("authelia_session", "")})
        verifier(code == 200 and auto.get("bg"), e + f"le cookie du portail seul n'ouvre pas de session ({code})")
        # le portail retire l'accès : la session est fermée
        RETIRES.add("naea@exemple.pf")
        code, _, _, _ = appel(port, "/api/data", cookies={"bg": n.get("bg", ""), "authelia_session": n.get("authelia_session", "")})
        code2, _, _, _ = appel(port, "/api/data", cookies={"bg": n.get("bg", "")})
        verifier(code == 401 and code2 == 401, e + f"accès retiré sur le portail, mais la session reste ouverte ({code}, {code2})")
        RETIRES.clear()
        # les sessions survivent à un redémarrage, et le portail en panne ne déconnecte pas
        arreter(proc)
        faux.shutdown()
        faux.server_close()
        proc, _ = lancer(env_portail)
        code, _, _, _ = appel(port, "/api/data", cookies={"bg": t.get("bg", ""), "authelia_session": t.get("authelia_session", "")})
        verifier(code == 200, e + f"après un redémarrage (portail en panne), Tuhiva est déconnecté ({code})")
        code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "tuhiva@msn.com", "motDePasse": "mdp-tuhiva"})
        verifier(code == 503, e + f"portail en panne : la connexion ne dit pas de réessayer ({code})")
        droits = oct(os.stat(os.path.join(donnees, "sessions.json")).st_mode & 0o777)
        verifier(droits == "0o600", e + f"le fichier des sessions est lisible par d'autres ({droits})")
        verifier(t.get("bg", "x") not in open(os.path.join(donnees, "sessions.json")).read(), e + "le jeton de session est gardé en clair")
        code, _, _, _ = appel(port, "/api/deconnexion", "POST", {}, cookies={"bg": t.get("bg", "")})
        code2, _, _, _ = appel(port, "/api/data", cookies={"bg": t.get("bg", "")})
        verifier(code == 200 and code2 == 401, e + f"« Se déconnecter » ne ferme pas la session ({code}, {code2})")
        # trop de mauvais mots de passe depuis le même appareil
        for _ in range(11):
            code, _, _, _ = appel(port, "/api/connexion", "POST", {"email": "x@exemple.pf", "motDePasse": ""})
        verifier(code == 429, e + f"les mauvais mots de passe ne sont pas limités ({code})")
finally:
    arreter(proc)
    shutil.rmtree(donnees, ignore_errors=True)

# 7. Lecture des relevés et tickets par Claude, face à une fausse API Claude (aucun appel au vrai service)
RECUS_IA = []
REPONSE_IA = {"code": 200}


class FausseAPI(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        corps = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        RECUS_IA.append({"cle": self.headers.get("x-api-key"), "version": self.headers.get("anthropic-version"), "corps": corps})
        if REPONSE_IA["code"] != 200:
            r = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode()
            self.send_response(REPONSE_IA["code"])
        else:
            texte = "Voici : " + json.dumps({
                "operations": [
                    {"date": "2026-11-23", "type": "depense", "xpf": 15453, "eur": None, "cat": "courses", "note": "Carrefour Arue", "moyen": "carte"},
                    {"date": "2026-11-17", "type": "depense", "xpf": None, "eur": 12.99, "cat": "inconnue", "note": "YouTube Premium", "moyen": "carte"},
                    {"date": "2026-11-27", "type": "revenu", "xpf": 575209, "cat": "salaire", "note": "Salaire"},
                    {"date": "pas une date", "type": "depense", "xpf": 100, "cat": "courses", "note": "Illisible"}],
                "ecartees": [{"texte": "Virement vers Livret A", "raison": "épargne"}], "doutes": ["Ligne 3 floue"]})
            r = json.dumps({"content": [{"type": "text", "text": texte}], "usage": {}}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(r)))
        self.end_headers()
        self.wfile.write(r)


donnees = tempfile.mkdtemp(prefix="budget-ia-")
fausse = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FausseAPI)
threading.Thread(target=fausse.serve_forever, daemon=True).start()
env_ia = base_env("test", donnees, BUDGET_LOCAL="1", ANTHROPIC_BASE_URL=f"http://127.0.0.1:{fausse.server_address[1]}")
env_ia.pop("ANTHROPIC_API_KEY", None)
proc, ok = lancer(env_ia)
e = "[lecture par Claude] "
try:
    verifier(ok, e + "le serveur ne démarre pas")
    if ok:
        port = int(env_ia["BUDGET_PORT"])
        _, d = donnees_de(port, TUHIVA)
        cid = d["carnets"][0]["id"]
        doc = {"carnet": cid, "fichiers": [{"type": "image/jpeg", "data": "AAAA"}, {"type": "application/pdf", "data": "JVBERi0="}]}
        verifier(d.get("ia") is False, e + "la page croit que la lecture est réglée sans clé")
        code, _, _, _ = appel(port, "/api/import", "POST", doc, entetes=TUHIVA)
        verifier(code == 503, e + f"sans clé, l'import ne dit pas qu'il faut la régler ({code})")
        code, _, _, _ = appel(port, "/api/admin/ia", "PUT", {"cle": "sk-ant-api03-" + "x" * 40}, entetes=NAEA)
        verifier(code == 403, e + f"un compte qui n'est pas administrateur peut régler la clé ({code})")
        code, _, _, _ = appel(port, "/api/admin/ia", entetes=NAEA)
        verifier(code == 403, e + f"un compte qui n'est pas administrateur voit l'état de la clé ({code})")
        code, _, _, _ = appel(port, "/api/admin/ia", "PUT", {"cle": "pas-une-cle"}, entetes=TUHIVA)
        verifier(code == 400, e + f"une fausse clé est acceptée ({code})")
        cle = "sk-ant-api03-" + "k" * 30 + "ABCD"
        code, _, _, _ = appel(port, "/api/admin/ia", "PUT", {"cle": cle}, entetes=TUHIVA)
        verifier(code == 200, e + f"Tuhiva ne peut pas enregistrer la clé ({code})")
        code, corps, _, _ = appel(port, "/api/admin/ia", entetes=TUHIVA)
        verifier(code == 200 and cle not in corps.decode() and json.loads(corps).get("fin") == "…ABCD", e + "la clé est renvoyée en entier")
        droits = oct(os.stat(os.path.join(donnees, "config.json")).st_mode & 0o777)
        verifier(droits == "0o600", e + f"le fichier de la clé est lisible par d'autres ({droits})")
        _, d = donnees_de(port, NAEA)
        verifier(d.get("ia") is True, e + "les autres comptes ne voient pas que l'import est réglé")
        code, corps, _, _ = appel(port, "/api/import", "POST", dict(doc, carnet=cid), entetes=NAEA)
        verifier(code == 404, e + f"Naea peut faire lire des documents pour le carnet de Tuhiva ({code})")
        code, corps, _, _ = appel(port, "/api/import", "POST", doc, entetes=TUHIVA)
        r = json.loads(corps) if code == 200 else {}
        ops = r.get("operations") or []
        verifier(code == 200 and len(ops) == 3, e + f"les opérations proposées ne reviennent pas ({code}, {len(ops)})")
        if len(ops) == 3:
            verifier(ops[0]["montant"] == 15453 and ops[0]["cat"] == "courses" and ops[0].get("moyen") == "carte", e + "opération en F mal reprise")
            verifier(ops[1]["montant"] == round(12.99 / 0.00838) and ops[1]["cat"] == "divers", e + f"montant en euros mal converti ou catégorie inconnue gardée ({ops[1]})")
            verifier(ops[2]["type"] == "revenu" and ops[2]["cat"] == "salaire", e + "revenu mal repris")
        verifier(r.get("ecartees") and any("Illisible" in t for t in r.get("doutes", [])), e + "lignes écartées ou douteuses perdues")
        if RECUS_IA:
            q = RECUS_IA[-1]
            types = [b["type"] for b in q["corps"]["messages"][0]["content"]]
            verifier(q["cle"] == cle and q["version"] and types == ["image", "document", "text"], e + f"demande à Claude mal faite ({types})")
            verifier("Remboursement à maman" in q["corps"]["messages"][0]["content"][-1]["text"],
                     e + "les catégories du carnet ne sont pas données à Claude")
        _, d2 = donnees_de(port, TUHIVA)
        verifier(not d2["carnets"][0]["data"]["operations"], e + "l'import a écrit dans le carnet sans que la personne valide")
        code, _, _, _ = appel(port, "/api/import", "POST", {"carnet": cid, "fichiers": [{"type": "text/html", "data": "AAAA"}]}, entetes=TUHIVA)
        verifier(code == 415, e + f"un fichier qui n'est ni PDF ni photo est accepté ({code})")
        code, _, _, _ = appel(port, "/api/import", "POST", doc, entetes=TUHIVA, ecriture=False)
        verifier(code == 403, e + f"import accepté sans l'en-tête X-Budget ({code})")
        REPONSE_IA["code"] = 401
        code, corps, _, _ = appel(port, "/api/import", "POST", doc, entetes=TUHIVA)
        verifier(code == 502 and "Réglages" in corps.decode(), e + f"une clé refusée par Claude n'est pas expliquée ({code})")
        code, _, _, _ = appel(port, "/api/admin/ia", "DELETE", entetes=TUHIVA)
        _, d = donnees_de(port, TUHIVA)
        verifier(code == 200 and d.get("ia") is False, e + "la clé ne se retire pas")
finally:
    arreter(proc)
    fausse.shutdown()
    shutil.rmtree(donnees, ignore_errors=True)

if problemes:
    print("Vérifications ÉCHOUÉES :")
    for p in problemes:
        print(" - " + p)
    sys.exit(1)
print("Vérifications OK")
