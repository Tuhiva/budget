# Budget : notes pour Claude

Réponds en français, avec des mots simples : Tuhiva n'est pas développeur.

## Le projet

Appli de suivi des dépenses (demande de Tuhiva le 03/12/2026), en F CFP. Équivalent en euros affiché sous chaque montant (demande de Tuhiva le 03/12/2026, parité fixe 1 000 F = 8,38 €, `PARITE_EUR`).
Faite sur le modèle de Tuhiva/planning et Tuhiva/pret-maman (écran de connexion, déploiement ; design « Tapa » à elle depuis le 04/12/2026) : en cas de doute, regarder comment c'est fait là-bas.

Choix de Tuhiva (03/12/2026) :
- Nom « Budget », adresses budget.tuhiva.fr / budget-test.tuhiva.fr, dépôt Tuhiva/budget.
- Ouverte aux proches (groupe `budget` du portail), avec **budget privé ou partagé** : chaque compte a son carnet privé, et chacun peut créer des carnets partagés.
- Catégories de départ : Logement, Courses, Restaurants et sorties, Transport (essence, ferry), Voiture, Santé, Téléphone et internet, Abonnements, Loisirs, Vêtements, Cadeaux, Remboursement à maman, Divers ; revenus : Salaire, Autres revenus. Modifiables dans l'appli (Réglages). `CATEGORIES` dans `server.py` ET `CATEGORIES_DEPART` dans `index.html` (`tests/check.py` vérifie qu'elles sont identiques).
- Saisie : montant, catégorie, date, moyen de paiement (carte, espèces, virement, chèque, autre), note, photo du ticket ou de la facture. Depuis le 04/12/2026 : import de relevés et de tickets lus par Claude (voir plus bas).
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

## Saisie en euros (demande de Tuhiva le 09/12/2026)

- Fiche d'ajout d'une opération et fiche « Chaque mois » : bouton F / € dans le champ montant (`brancherDevise`, `montantDe`, `remplirChampDevise`). En €, le montant est converti en F (`PARITE_EUR`, arrondi au franc) ; **seul le montant en F est enregistré**. Dernier choix gardé dans le navigateur (`budget-devise`) pour les nouvelles saisies ; une opération existante s'ouvre toujours en F.

## Ajouts du 07/12/2026 (demande de Tuhiva, idées 1 à 6)

- **Photo du ticket lue** : dans la fiche d'ajout d'une dépense, la photo ajoutée est envoyée à `POST /api/import` (si la clé est là) ; la fiche est remplie (montant et note s'ils sont vides, date si elle n'a pas été changée, catégorie si aucune, moyen). Compte dans les 20 lectures par jour.
- **Alertes** : bandeau en haut de l'onglet Mois (`afficherAlertes`) pour chaque catégorie à 80 % (`SEUIL_PROCHE`) ou plus de son budget ; toucher = ses dépenses.
- **Épargne** : `objectifs[{id, nom, cible, echeance? "AAAA-MM", couleur?, versements[{id, date, montant (négatif = repris), par?, note?}], cree?}]`, jauge remplie à la main (« Mettre de côté », choix de Tuhiva), conseil « X par mois » jusqu'à l'échéance. Ne compte pas dans les dépenses.
- **Bilan du mois** : comparaison avec le mois d'avant dans « Bilan du mois » (mois en cours : comparé à la même date), carte « Ton bilan de … est prêt » du 1er au 10 (gardée fermée dans le navigateur, `budget-bilan-vu-<carnet>-<mois>`).
- **Qui doit combien à qui** (carnet partagé) : depuis le début, dépenses à parts égales entre les membres actuels, moins `remboursements[{id, de, a, montant, date, cree?}]` (« Remboursé », annulable). `comptes()` donne le moins de virements possible.
- **Export** (Réglages) : période (mois affiché, année, tout, dates) ; Excel = vrai `.xlsx` écrit dans la page (zip sans compression, feuilles « Opérations » et « Par catégorie ») ; PDF = résumé `#impression` mis en page pour l'impression (`@media print`), puis `window.print()` (« Enregistrer en PDF »).

## Import de relevés et tickets, lus par Claude (demande de Tuhiva, 04/12/2026)

- Bouton « Importer un relevé ou un ticket » (onglet Dépenses, et lien dans la fiche d'ajout) : 1 à 5 PDF ou photos (`IA_FICHIERS`), `POST /api/import` `{carnet, fichiers:[{type, nom, donnees base64}]}`. Le serveur appelle l'API Claude comme le ferry (`/v1/messages`, `anthropic-version 2023-06-01`, modèle `IA_MODELE`, variable `BUDGET_AI_MODEL`) et renvoie des propositions `{operations, ecartees, doutes}` ; **il n'écrit rien**. La page les montre (cocher, corriger note, montant, date, catégorie ; doublon probable = même date, montant et type, pas coché) et les ajoute par `modifier()`.
- Règles données à Claude (`consigne_ia`) : un ticket = une opération (total payé), ticket TPE + ticket de caisse du même achat = une seule, virements internes, épargne, remboursement de la carte, annulations et totaux laissés de côté, euros convertis en F (`PARITE_EUR`).
- Clé : la même que le ferry (compte Anthropic de Tuhiva). Collée dans Réglages → « Lecture des relevés et tickets » par un admin du portail (`GET/PUT/DELETE /api/admin/ia`), gardée dans `donnees/config.json` (600), jamais renvoyée (4 derniers caractères seulement). Ou variable `ANTHROPIC_API_KEY`. À coller séparément en test et en prod.
- 20 lectures par personne et par jour (`IA_PAR_JOUR`, date de Tahiti). Les documents ne sont pas gardés par l'appli.
- Essai : `tests/check.py` (faux serveur Anthropic par `ANTHROPIC_BASE_URL`).

## Connexion (comme le planning)

- Toujours en mode « appli » sur le VPS : `BUDGET_PORTAIL` est dans les services écrits par `budget.sh`. `POST /api/connexion` → portail, session de l'appli : cookie `bg`, 90 jours, empreintes dans `donnees/sessions.json` (600). Les en-têtes `Remote-*` ne sont jamais crus dans ce mode. En-tête `X-Budget: 1` exigé pour toute écriture.
- **Sans `BUDGET_PORTAIL` ni `BUDGET_LOCAL=1`, le serveur refuse de démarrer.** `BUDGET_LOCAL=1` = essai sur un ordinateur, compte lu dans les en-têtes `Remote-*` (Tuhiva s'il n'y en a pas).
- La page se lit sans connexion : elle ne doit contenir ni montant ni e-mail.

## Design « Tapa » (choisi par Tuhiva le 04/12/2026, remplace « Lagon »)

Raison : Tuhiva trouvait que ses applis (toutes en « Lagon ») se ressemblaient trop. Choisi parmi 3 propositions (page de design claude.ai « Budget — 3 designs » : Ticket, Néon, Tapa) : **la C (Tapa) avec la barre d'onglets de la B (Néon)**, aux couleurs de la C.

- Sable `#F1E7D6` (fond), cartes crème `#FFFBF4` 18 px, encre `#2B1B11`, en-tête brun `#3A2518` (variable `--mer`, nom gardé), ocre `#D9A441`, boutons terre cuite `#B5532A`, revenus vert olive `#4A6B37`. Frise inspirée du tapa sous l'en-tête (`--tapa`, `.mer::after`), plus de relief découpé.
- Police Bricolage Grotesque (version variable, poids 200 à 800) pour tout. **Polices dans la page, plus rien chez Google** (demande de Tuhiva, 09/12/2026) : `<style id="polices">` en tête de la page, polices en `data:` (paquets npm @fontsource, licence SIL OFL, caractères latins), CSP `font-src data:`. Pas en fichiers à part, parce que la mise à jour automatique n'installe que sa liste de fichiers. La page porte un `ETag` : un téléphone qui l'a déjà reçoit 304.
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
