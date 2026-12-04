# Budget : notes pour Claude

Réponds en français, avec des mots simples : Tuhiva n'est pas développeur.

## Le projet

Appli de suivi des dépenses (demande de Tuhiva le 03/12/2026), en F CFP. Équivalent en euros affiché sous chaque montant (demande de Tuhiva le 03/12/2026, parité fixe 1 000 F = 8,38 €, `PARITE_EUR`).
Faite sur le modèle de Tuhiva/planning et Tuhiva/pret-maman (écran de connexion, déploiement ; design « Tapa » à elle depuis le 04/12/2026) : en cas de doute, regarder comment c'est fait là-bas.

Choix de Tuhiva (03/12/2026) :
- Nom « Budget », adresses budget.tuhiva.fr / budget-test.tuhiva.fr, dépôt Tuhiva/budget.
- Ouverte aux proches (groupe `budget` du portail), avec **budget privé ou partagé** : chaque compte a son carnet privé, et chacun peut créer des carnets partagés.
- Catégories de départ : Logement, Courses, Restaurants et sorties, Transport (essence, ferry), Voiture, Santé, Téléphone et internet, Abonnements, Loisirs, Vêtements, Cadeaux, Remboursement à maman, Divers ; revenus : Salaire, Autres revenus. Modifiables dans l'appli (Réglages). `CATEGORIES` dans `server.py` ET `CATEGORIES_DEPART` dans `index.html` (`tests/check.py` vérifie qu'elles sont identiques).
- Saisie : montant, catégorie, date, moyen de paiement (carte, espèces, virement, chèque, autre), note, photo du ticket ou de la facture. Pas d'import de relevé de banque (Tuhiva préfère la photo du ticket). La photo est seulement gardée : **pas de lecture automatique** du ticket pour l'instant (idée possible plus tard).
- Opérations « chaque mois » (loyer, abonnements, salaire) ajoutées toutes seules le jour venu.
- Budget par catégorie et par mois, avertissement à 80 % (`SEUIL_PROCHE`), revenus pour voir ce qu'il reste.
- Données de départ : aucune (on part de zéro).

## Carnets

- Un carnet = un fichier `donnees/carnets/<id>.json` (`{rev, maj, env, data}`), copie horodatée à chaque modification dans `sauvegardes/` (200 par carnet).
- Carnet privé : id `p` + empreinte de l'e-mail (`id_perso`), créé à vide au premier enregistrement. Personne d'autre ne le voit.
- Carnet partagé : id `c…`, créé par `POST /api/carnets` (`{nom, membres}`). Tous les membres lisent et écrivent les opérations, catégories, « chaque mois ». **Seul le créateur** (`proprietaire`) change le nom et les membres (le serveur garde ceux d'avant pour les autres) et le supprime (`DELETE`, carnet déplacé dans `donnees/supprimes/`, pas effacé). Un membre peut le quitter (`POST /api/carnets/<id>/quitter`). Un membre doit aussi avoir l'accès « Budget » sur le portail.
- `data` : `{version, nom, type: perso|partage, proprietaire, membres, noms, categories[{id, nom, couleur, type: depense|revenu, plafond?, archivee?}], operations[{id, type, montant (F entiers), date, cat, note?, moyen?, photo?, par?, rec?, mois?, cree?}], recurrentes[{id, type, montant, cat, jour, debut "AAAA-MM", fin?, note?, moyen?, par?, sautes[]}]}`. Vérifié par `valide()`.
- Enregistrement : `PUT /api/carnets/<id>` avec le carnet entier et `rev` (409 si modifié ailleurs). La page rejoue alors toute seule sa modification sur la version relue (`modifier()` garde les modifications en attente comme des fonctions) : pas de message d'erreur pour un conflit entre deux membres.
- « Chaque mois » : la page crée les opérations manquantes (`aAjouter`, 24 mois en arrière au plus) avec `rec` + `mois` ; une opération supprimée ou déplacée met son mois dans `sautes` pour ne pas revenir.
- Photos : `POST /api/photo?carnet=<id>` (JPEG réduit à 1600 px par la page, 5 Mo au plus), `GET /api/photo/<carnet>/<id>.jpg` pour les membres seulement. Les photos plus utilisées sont effacées au bout de 2 jours (`nettoyer_photos`).
- Onglet Graphiques : « Catégories comptées » (bloc repliable en haut, demande de Tuhiva le 03/12/2026) pour retirer des catégories de dépenses des 3 graphiques (sur téléphone) ; sur grand écran ce bloc est caché et ce sont des coches devant chaque catégorie de « Répartition » (les retirées restent listées, barrées) ; réglage gardé dans le navigateur, par carnet (`budget-graph-masquees-<id>`), ne change pas les données.
- Carnet partagé, onglet Mois : « Qui a payé » et la part de chacun (dépenses divisées à parts égales).

## Connexion (comme le planning)

- Toujours en mode « appli » sur le VPS : `BUDGET_PORTAIL` est dans les services écrits par `budget.sh`. `POST /api/connexion` → portail, session de l'appli : cookie `bg`, 90 jours, empreintes dans `donnees/sessions.json` (600). Les en-têtes `Remote-*` ne sont jamais crus dans ce mode. En-tête `X-Budget: 1` exigé pour toute écriture.
- **Sans `BUDGET_PORTAIL` ni `BUDGET_LOCAL=1`, le serveur refuse de démarrer.** `BUDGET_LOCAL=1` = essai sur un ordinateur, compte lu dans les en-têtes `Remote-*` (Tuhiva s'il n'y en a pas).
- La page se lit sans connexion : elle ne doit contenir ni montant ni e-mail.

## Design « Tapa » (choisi par Tuhiva le 04/12/2026, remplace « Lagon »)

Raison : Tuhiva trouvait que ses applis (toutes en « Lagon ») se ressemblaient trop. Choisi parmi 3 propositions (page de design claude.ai « Budget — 3 designs » : Ticket, Néon, Tapa) : **la C (Tapa) avec la barre d'onglets de la B (Néon)**, aux couleurs de la C.

- Sable `#F1E7D6` (fond), cartes crème `#FFFBF4` 18 px, encre `#2B1B11`, en-tête brun `#3A2518` (variable `--mer`, nom gardé), ocre `#D9A441`, boutons terre cuite `#B5532A`, revenus vert olive `#4A6B37`. Frise inspirée du tapa sous l'en-tête (`--tapa`, `.mer::after`), plus de relief découpé.
- Police Bricolage Grotesque (Google Fonts, autorisée dans la CSP) pour tout.
- Téléphone : barre d'onglets en pilule brune flottante, onglet actif en pilule ocre ; bouton rond « + » terre cuite à droite de la barre (texte « Ajouter » caché mais lu par les lecteurs d'écran). Grand écran (`@media (min-width:900px)`) : onglets dans l'en-tête (actif ocre), bouton « + Ajouter » en bas à droite, vues en deux colonnes.
- Onglet Mois : « Par catégorie » en cases de couleur (comme la maquette C, demande de Tuhiva le 04/12/2026) : 3 par ligne sur téléphone, 4 sur grand écran ; montant, euros, part du total ou budget (barre blanche, bord ocre si proche, rose si dépassé) ; toucher une case = ses dépenses.
- Couleurs de catégories terreuses (`CATEGORIES` / `CATEGORIES_DEPART`, `PALETTE`) ; une catégorie de départ qui a encore sa couleur « Lagon » (`COULEURS_AVANT`) prend la nouvelle au chargement (`normaliser`).
- Icônes : portefeuille crème sur brun en prod, jaunes en test. `theme-color` `#3A2518` (jaune en test, remplacé par `server.py`). Couleur de la tuile du portail : `#BE4A6E` (inchangée).

## Version de test : https://budget-test.tuhiva.fr (branche `test`)

- **budget.tuhiva.fr** suit `main` (service `budget`, port 8097, `/srv/apps/budget`), **budget-test.tuhiva.fr** suit `test` (service `budget-test`, port 8098, `/srv/apps/budget-test`).
- **Façon de travailler** : chaque changement part d'abord sur `test`. On ne met sur `main` que quand Tuhiva le demande (« mets en prod »).

## Déploiement : chaque push sur `main` part en ligne

Le VPS vérifie le dépôt chaque minute (`budget-update.timer`, `budget-test-update.timer`, clé `/root/.ssh/budget_deploy`). Avant l'installation : `python3 tests/check.py` (utilisateur `budget`) ; échec = version refusée. Serveur muet après la mise à jour = retour à la version précédente. Historique : `sudo tail /srv/apps/budget(-test)/deploy.log`. Seuls les fichiers de `app/` sont installés.

Avant chaque push :
1. `python3 tests/check.py` doit afficher « Vérifications OK ».
2. Tester l'interface dans un navigateur, en largeur mobile (390 px) et sur grand écran.
3. Message de commit court, en français, qui dit ce qui change pour l'utilisateur.

`deploy/budget-update.sh` et `budget.sh` ne sont pas relancés automatiquement : dis-le à Tuhiva si tu les modifies.

## Portail

Ligne `budget` dans `applis.json` du dépôt Tuhiva/portail (`acces: appli`, ports 8097/8098) : groupe d'accès, tuile « Budget » dans « Mes applis », interrupteur dans l'onglet Administration. Changement du portail = avec l'accord de Tuhiva (pas de version de test du portail).

## Fichiers

- `app/index.html` : toute la page (HTML, CSS, un seul `<script>`).
- `app/server.py` : serveur Python sans dépendance.
- `app/icon-*.png` : icônes (portefeuille, bleu mer en prod, jaunes en test).
- `tests/check.py`, `deploy/`, `budget.sh` (installation : services, Caddy `/etc/caddy/budget.caddy`, `copier-donnees`).
- **Jamais dans Git** : les données (`/srv/apps/budget*/donnees`).
