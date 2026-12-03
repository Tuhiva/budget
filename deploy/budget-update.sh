#!/usr/bin/env bash
# Installe la dernière version publiée sur GitHub.
# Lancé chaque minute par budget-update.timer (branche main → budget.tuhiva.fr)
# et budget-test-update.timer (branche test → budget-test.tuhiva.fr).
# Variables (valeurs par défaut = version en exploitation) : BUDGET_APP, BUDGET_BRANCH, BUDGET_SERVICE, BUDGET_PORT.
#   sudo budget-update --force             réinstalle la version actuelle du dépôt (prod)
#   tail /srv/apps/budget/deploy.log       historique des mises à jour (prod)
#   tail /srv/apps/budget-test/deploy.log  historique des mises à jour (test)
set -uo pipefail
APP=${BUDGET_APP:-/srv/apps/budget} BRANCH=${BUDGET_BRANCH:-main} SERVICE=${BUDGET_SERVICE:-budget} PORT=${BUDGET_PORT:-8097}
REPO=$APP/repo LOG=$APP/deploy.log FAILED=$APP/deploy.failed
FICHIERS=(index.html server.py icon-180.png icon-512.png icon-180-test.png icon-512-test.png)
log() { echo "$(date '+%F %T') $*" >>"$LOG"; echo "$*"; }
cd "$REPO" || { echo "Dépôt introuvable : $REPO"; exit 1; }
exec 9>"$APP/.update.lock"; flock -n 9 || exit 0

git fetch -q origin "$BRANCH" 2>/dev/null || exit 0      # pas de réseau : on réessaiera
OLD=$(git rev-parse HEAD) NEW=$(git rev-parse "origin/$BRANCH")
if [ "${1:-}" != --force ]; then
  [ "$OLD" = "$NEW" ] && exit 0
  [ -f "$FAILED" ] && [ "$(cat "$FAILED")" = "$NEW" ] && exit 0   # version déjà refusée
fi
desc() { git log -1 --format='%h « %s »' "$1"; }

# Vérifications, lancées avec l'utilisateur budget (pas root)
check() { runuser -u budget -- python3 tests/check.py >>"$LOG" 2>&1; }

install_files() {
  local f
  for f in "${FICHIERS[@]}"; do install -o budget -g budget -m 640 "app/$f" "$APP/app/$f" || return 1; done
  systemctl restart "$SERVICE" 9>&-
  for _ in 1 2 3 4 5 6 7 8 9 10; do sleep 1; curl -fs -o /dev/null "http://127.0.0.1:$PORT/api/sante" && return 0; done
  return 1
}

git reset -q --hard "$NEW"
if ! check; then
  echo "$NEW" >"$FAILED"; git reset -q --hard "$OLD"
  log "REFUSÉE $(desc "$NEW") : les vérifications échouent, la version en ligne ne change pas"
  exit 1
fi
if install_files; then
  rm -f "$FAILED"; log "EN LIGNE $(desc HEAD)"; exit 0
fi
echo "$NEW" >"$FAILED"
log "ÉCHEC $(desc "$NEW") : le serveur ne répond pas, retour à la version précédente"
git reset -q --hard "$OLD"
install_files && log "EN LIGNE $(desc HEAD) (version précédente)" || log "ATTENTION : la version précédente ne répond pas non plus"
exit 1
