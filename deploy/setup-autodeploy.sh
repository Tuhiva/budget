#!/usr/bin/env bash
# Active la mise à jour automatique depuis GitHub, pour budget (branche main) et budget-test (branche test).
# À lancer une seule fois, après avoir cloné le dépôt dans /srv/apps/budget/repo :
#   sudo bash /srv/apps/budget/repo/deploy/setup-autodeploy.sh
# À relancer seulement si deploy/budget-update.sh change.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Lance ce script avec sudo"; exit 1; }
CLE=/root/.ssh/budget_deploy
SSHCMD="ssh -i $CLE -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
PROD=/srv/apps/budget TEST=/srv/apps/budget-test
[ -d "$PROD/repo/.git" ] || { echo "Le dépôt n'est pas dans $PROD/repo"; exit 1; }
[ -f "$PROD/app/server.py" ] && [ -f "$TEST/app/server.py" ] || { echo "Installe d'abord l'appli : sudo bash $PROD/repo/budget.sh installer"; exit 1; }
command -v node >/dev/null || echo "Remarque : node n'est pas installé, la vérification du JavaScript sera sautée."

git -C "$PROD/repo" config core.sshCommand "$SSHCMD"
git -C "$PROD/repo" fetch -q origin main test || { echo "Le serveur n'arrive pas à lire le dépôt GitHub : vérifie la clé de déploiement."; exit 1; }

# Une deuxième copie du dépôt pour la version de test (branche test)
if [ ! -d "$TEST/repo/.git" ]; then
  git -c core.sshCommand="$SSHCMD" clone -q --branch test "$(git -C "$PROD/repo" remote get-url origin)" "$TEST/repo"
  git -C "$TEST/repo" config core.sshCommand "$SSHCMD"
fi

install -m 755 "$PROD/repo/deploy/budget-update.sh" /usr/local/bin/budget-update

unite() {   # $1 = nom, $2 = dossier, $3 = branche, $4 = service, $5 = port, $6 = adresse
  cat > "/etc/systemd/system/$1.service" <<UNIT
[Unit]
Description=Mise à jour de Budget ($6) depuis GitHub
After=network-online.target

[Service]
Type=oneshot
Environment=BUDGET_APP=$2 BUDGET_BRANCH=$3 BUDGET_SERVICE=$4 BUDGET_PORT=$5
ExecStart=/usr/local/bin/budget-update
UNIT
  cat > "/etc/systemd/system/$1.timer" <<UNIT
[Unit]
Description=Vérifie chaque minute s'il y a une nouvelle version de Budget ($6)

[Timer]
OnBootSec=1min
OnUnitActiveSec=1min
AccuracySec=5s

[Install]
WantedBy=timers.target
UNIT
}
unite budget-update      "$PROD" main budget      8097 budget.tuhiva.fr
unite budget-test-update "$TEST" test budget-test 8098 budget-test.tuhiva.fr
systemctl daemon-reload
systemctl enable --now budget-update.timer budget-test-update.timer >/dev/null 2>&1

echo "Première installation depuis GitHub…"
BUDGET_APP=$PROD BUDGET_BRANCH=main BUDGET_SERVICE=budget BUDGET_PORT=8097 /usr/local/bin/budget-update --force
BUDGET_APP=$TEST BUDGET_BRANCH=test BUDGET_SERVICE=budget-test BUDGET_PORT=8098 /usr/local/bin/budget-update --force
echo
echo "Mise à jour automatique activée :"
echo "  branche test → https://budget-test.tuhiva.fr   (historique : sudo tail $TEST/deploy.log)"
echo "  branche main → https://budget.tuhiva.fr        (historique : sudo tail $PROD/deploy.log)"
