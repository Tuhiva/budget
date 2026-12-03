# Budget

Le suivi des dépenses de Tuhiva et de ses proches, en F CFP.
Chacun a son carnet privé (« Mon budget ») et peut créer des carnets partagés (budget à deux, vacances…).
Dépenses et revenus, catégories avec un budget par mois (avertissement à 80 %), opérations qui reviennent chaque mois,
photo du ticket de caisse ou de la facture, graphiques mois par mois, export pour Excel.

- Prod : https://budget.tuhiva.fr (branche `main`)
- Test : https://budget-test.tuhiva.fr (branche `test`, bandeau jaune, données séparées)
- Comptes : ceux du portail tuhiva.fr (groupe « budget »), avec l'écran de connexion de l'appli, comme le ferry et « Prêt de maman ».

## Comment se font les mises à jour

Le VPS regarde GitHub chaque minute.

1. Un changement est envoyé sur la branche `test` : il arrive sur budget-test.tuhiva.fr.
2. Quand c'est bon, `test` est fusionnée dans `main` : le changement arrive sur budget.tuhiva.fr.

Avant d'installer, le VPS lance `python3 tests/check.py`. Si les vérifications échouent, ou si l'appli ne répond plus, l'ancienne version reste en ligne.
Les données (sur le VPS) ne sont jamais dans ce dépôt et ne bougent pas pendant une mise à jour.

## Première installation (une seule fois, sur le VPS)

Avant : l'appli doit être dans la liste du portail (ligne `budget` dans `applis.json` du dépôt Tuhiva/portail, déjà installée),
et les adresses budget.tuhiva.fr et budget-test.tuhiva.fr doivent pointer vers le VPS chez OVH.

1. Créer la clé de déploiement et l'afficher :

   ```
   sudo ssh-keygen -t ed25519 -N "" -C budget-vps -f /root/.ssh/budget_deploy && sudo cat /root/.ssh/budget_deploy.pub
   ```

2. Sur GitHub, dans le dépôt : **Settings**, **Deploy keys**, **Add deploy key**. Coller la ligne affichée, titre « VPS », sans cocher « Allow write access ».

3. Copier le dépôt sur le VPS, installer l'appli, puis activer la mise à jour automatique :

   ```
   sudo git clone -c core.sshCommand="ssh -i /root/.ssh/budget_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" git@github.com:Tuhiva/budget.git /srv/apps/budget/repo
   sudo bash /srv/apps/budget/repo/budget.sh installer
   sudo bash /srv/apps/budget/repo/deploy/setup-autodeploy.sh
   ```

4. Donner l'accès aux proches : onglet Administration de https://apps.tuhiva.fr (interrupteur « Budget »).

## Commandes utiles sur le VPS

```
sudo tail /srv/apps/budget/deploy.log                     # historique des mises à jour (prod)
sudo tail /srv/apps/budget-test/deploy.log                # historique des mises à jour (test)
sudo bash /srv/apps/budget/repo/budget.sh etat            # tout répond ?
sudo bash /srv/apps/budget/repo/budget.sh copier-donnees  # le test repart d'une copie de la prod
```

## Essayer sur un ordinateur

```
BUDGET_LOCAL=1 BUDGET_ENV=test BUDGET_PORT=8716 BUDGET_DATA_DIR=/tmp/budget-donnees python3 app/server.py   # http://127.0.0.1:8716
```
