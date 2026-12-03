#!/usr/bin/env bash
# =============================================================================
#  Budget : installation sur le VPS (Caddy), sur le modèle de « Prêt de maman »
#
#  sudo bash budget.sh installer        première installation (prod + test, Caddy)
#  sudo bash budget.sh etat             vérifie que budget et budget-test répondent
#  sudo bash budget.sh copier-donnees   le test repart d'une copie des données de prod
#  sudo bash budget.sh desinstaller     retire l'appli de Caddy et arrête ses services (garde les données)
#
#  L'appli a son propre écran de connexion (comptes du portail tuhiva.fr, groupe « budget ») : Caddy la laisse
#  passer et elle demande elle-même au portail. Les mises à jour passent par GitHub : branche test →
#  budget-test.tuhiva.fr, branche main → budget.tuhiva.fr (voir deploy/setup-autodeploy.sh).
# =============================================================================
set -euo pipefail

# ---- Réglages ----------------------------------------------------------------
DOMAINE_PROD="${DOMAINE_PROD:-budget.tuhiva.fr}"
DOMAINE_TEST="${DOMAINE_TEST:-budget-test.tuhiva.fr}"
PORT_PROD="${PORT_PROD:-8097}"
PORT_TEST="${PORT_TEST:-8098}"
APPS="${APPS:-/srv/apps}"
COMPTE="budget"                                   # utilisateur système de l'appli
CADDYFILE="${CADDYFILE:-/etc/caddy/Caddyfile}"
CADDY_SITES="${CADDY_SITES:-/etc/caddy/budget.caddy}"
LIGNE_IMPORT="import $CADDY_SITES"
AUTRES_SITES=(ferry.tuhiva.fr pret.tuhiva.fr planning.tuhiva.fr apps.tuhiva.fr)   # vérifiés après chaque changement de Caddy
SYSTEMD="${SYSTEMD:-/etc/systemd/system}"
PORTAIL_INTERNE="${PORTAIL_INTERNE:-http://127.0.0.1:9091}"   # le portail de comptes (Authelia), vu depuis le serveur
PORTAIL_PUBLIC="${PORTAIL_PUBLIC:-https://compte.tuhiva.fr}"
# -----------------------------------------------------------------------------

ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$ICI/app"
FICHIERS=(index.html server.py icon-180.png icon-512.png icon-180-test.png icon-512-test.png)
DIR_PROD="$APPS/budget"
DIR_TEST="$APPS/budget-test"

vert()  { printf '\033[32m%s\033[0m\n' "$*"; }
jaune() { printf '\033[33m%s\033[0m\n' "$*"; }
stop()  { printf '\033[31mErreur : %s\033[0m\n' "$*" >&2; exit 1; }

besoin_root() { [ "$(id -u)" -eq 0 ] || stop "lance la commande avec sudo."; }
verifier_source() { for f in "${FICHIERS[@]}"; do [ -f "$SRC/$f" ] || stop "fichier manquant : app/$f"; done; }

copier_app() {   # $1 = dossier cible, $2 = dossier source
  install -d -o "$COMPTE" -g "$COMPTE" -m 750 "$1" "$1/app" "$1/donnees"
  for f in "${FICHIERS[@]}"; do install -o "$COMPTE" -g "$COMPTE" -m 640 "$2/$f" "$1/app/$f"; done
}

ecrire_service() {   # $1 = nom du service, $2 = prod|test, $3 = port, $4 = dossier, $5 = adresse publique
  local py; py="$(command -v python3)"
  cat > "$SYSTEMD/$1.service" <<EOF
[Unit]
Description=Budget ($2)
After=network.target

[Service]
Type=simple
User=$COMPTE
Group=$COMPTE
Environment=BUDGET_ENV=$2
Environment=BUDGET_PORT=$3
Environment=BUDGET_HOST=127.0.0.1
Environment=BUDGET_STATIC_DIR=$4/app
Environment=BUDGET_DATA_DIR=$4/donnees
Environment=BUDGET_PORTAIL=$PORTAIL_INTERNE
Environment=BUDGET_PORTAIL_URL=$PORTAIL_PUBLIC
Environment=BUDGET_HOTE=$5
ExecStart=$py $4/app/server.py
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$4/donnees

[Install]
WantedBy=multi-user.target
EOF
}

attendre() {   # $1 = port
  for _ in $(seq 1 20); do
    curl -fsS "http://127.0.0.1:$1/api/sante" >/dev/null 2>&1 && return 0
    sleep 0.5
  done
  return 1
}

bloc_site() {   # $1 = domaine, $2 = port
  printf '%s {\n' "$1"
  printf '\tencode zstd gzip\n'
  printf '\t# L'\''appli vérifie elle-même la connexion (comptes du portail) : Caddy laisse passer, sans les en-têtes Remote-*\n'
  printf '\treverse_proxy 127.0.0.1:%s {\n' "$2"
  printf '\t\theader_up -Remote-User\n\t\theader_up -Remote-Groups\n\t\theader_up -Remote-Email\n\t\theader_up -Remote-Name\n\t}\n}\n'
}

ecrire_sites() {
  {
    printf '# Budget : fichier écrit par budget.sh, importé à la fin de %s\n\n' "$CADDYFILE"
    bloc_site "$DOMAINE_PROD" "$PORT_PROD"
    printf '\n'
    bloc_site "$DOMAINE_TEST" "$PORT_TEST"
  } > "$CADDY_SITES"
  chown root:root "$CADDY_SITES"; chmod 644 "$CADDY_SITES"
}

valider_et_recharger() {   # $1 = copie du Caddyfile à remettre si la validation échoue (facultatif)
  if ! caddy validate --config "$CADDYFILE" --adapter caddyfile >/tmp/budget-validation.log 2>&1; then
    tail -n 15 /tmp/budget-validation.log >&2
    if [ -n "${1:-}" ] && [ -f "$1" ]; then cp -a "$1" "$CADDYFILE"; jaune "Caddyfile remis comme avant."; fi
    stop "Caddy refuse la nouvelle configuration. Rien n'a été rechargé : les autres applis tournent comme avant."
  fi
  systemctl reload caddy
  vert "Caddy rechargé (sans coupure)."
}

code_https() { curl -s -o /dev/null -m 10 -w '%{http_code}' "https://$1/" 2>/dev/null || true; }

verifier_sites() {
  echo "Vérification des adresses (le premier certificat HTTPS peut prendre quelques secondes)…"
  local d c i
  for d in "${AUTRES_SITES[@]}" "$DOMAINE_PROD" "$DOMAINE_TEST"; do
    c=000
    for i in $(seq 1 12); do c="$(code_https "$d")"; [ "$c" != "000" ] && break; sleep 3; done
    case "$c" in
      2??|3??|401) vert "  $d : répond ($c)";;
      *) jaune "  $d : code $c (si c'est 000 pour budget : l'adresse n'existe peut-être pas encore chez OVH)";;
    esac
  done
}

cmd_installer() {
  besoin_root; verifier_source
  command -v caddy   >/dev/null || stop "caddy introuvable."
  systemctl is-active --quiet caddy || stop "le service caddy n'est pas actif."
  command -v python3 >/dev/null || stop "python3 introuvable."
  command -v curl    >/dev/null || stop "curl introuvable."
  [ -f "$CADDYFILE" ] || stop "$CADDYFILE introuvable."
  curl -fsS -m 5 "$PORTAIL_INTERNE/api/health" >/dev/null 2>&1 \
    || stop "le portail de comptes ne répond pas ($PORTAIL_INTERNE) : rien n'a été changé."
  for port in "$PORT_PROD" "$PORT_TEST"; do
    if ss -ltn | awk '{print $4}' | grep -qE "[:.]$port\$" && ! systemctl is-active --quiet budget && ! systemctl is-active --quiet budget-test; then
      stop "le port $port est déjà pris. Change PORT_PROD / PORT_TEST en haut du script (et dans applis.json du portail)."
    fi
  done

  # 1. L'appli et ses deux services
  id "$COMPTE" >/dev/null 2>&1 || useradd --system --home-dir "$DIR_PROD" --shell /usr/sbin/nologin "$COMPTE"
  copier_app "$DIR_TEST" "$SRC"
  copier_app "$DIR_PROD" "$SRC"
  runuser -u "$COMPTE" -- test -r "$DIR_PROD/app/server.py" || stop "l'utilisateur $COMPTE ne peut pas lire $APPS (droits du dossier) : ls -ld $APPS"
  ecrire_service budget prod "$PORT_PROD" "$DIR_PROD" "$DOMAINE_PROD"
  ecrire_service budget-test test "$PORT_TEST" "$DIR_TEST" "$DOMAINE_TEST"
  systemctl daemon-reload
  systemctl enable --now budget budget-test >/dev/null
  systemctl restart budget budget-test
  attendre "$PORT_PROD" || stop "la prod ne répond pas : journalctl -u budget -n 50"
  attendre "$PORT_TEST" || stop "le test ne répond pas : journalctl -u budget-test -n 50"
  curl -fsS "http://127.0.0.1:$PORT_PROD/api/sante" | grep -q '"connexion": "appli"' \
    || stop "l'appli ne vérifie pas les comptes comme prévu : Caddy n'a pas été touché (journalctl -u budget -n 50)."
  vert "Services budget (port $PORT_PROD) et budget-test (port $PORT_TEST) démarrés, avec leur écran de connexion."

  # 2. Caddy : un fichier à part + une ligne d'import à la fin du Caddyfile
  ecrire_sites
  local copie=""
  if ! grep -qxF "$LIGNE_IMPORT" "$CADDYFILE"; then
    copie="$CADDYFILE.avant-budget"
    cp -a "$CADDYFILE" "$copie"
    vert "Copie de sécurité : $copie"
    printf '\n%s\n' "$LIGNE_IMPORT" >> "$CADDYFILE"
  fi
  valider_et_recharger "$copie"
  verifier_sites

  echo
  vert "C'est en place :"
  echo "  prod : https://$DOMAINE_PROD"
  echo "  test : https://$DOMAINE_TEST"
  echo "Étape suivante : la mise à jour automatique depuis GitHub (README.md)."
}

cmd_copier_donnees() {
  besoin_root
  [ -d "$DIR_PROD/donnees/carnets" ] || stop "pas encore de données en prod."
  read -r -p "Remplacer les données de test (carnets et photos) par une copie de la prod ? (o/N) " r
  [ "$r" = "o" ] || [ "$r" = "O" ] || { echo "Rien n'a changé."; exit 0; }
  systemctl stop budget-test
  for d in carnets photos; do
    rm -rf "${DIR_TEST:?}/donnees/$d"
    [ -d "$DIR_PROD/donnees/$d" ] && cp -a "$DIR_PROD/donnees/$d" "$DIR_TEST/donnees/$d"
  done
  chown -R "$COMPTE:$COMPTE" "$DIR_TEST/donnees"
  systemctl start budget-test
  vert "Données de prod copiées dans le test (les connexions du test restent les mêmes)."
}

cmd_etat() {
  for s in budget:"$PORT_PROD" budget-test:"$PORT_TEST"; do
    if curl -fsS "http://127.0.0.1:${s#*:}/api/sante" >/dev/null 2>&1; then vert "${s%%:*} : OK"; else jaune "${s%%:*} : ne répond pas (journalctl -u ${s%%:*} -n 50)"; fi
  done
  verifier_sites
}

cmd_desinstaller() {
  besoin_root
  read -r -p "Retirer l'appli de Caddy et arrêter ses services ? Les données restent dans $APPS. (o/N) " r
  [ "$r" = "o" ] || [ "$r" = "O" ] || { echo "Rien n'a changé."; exit 0; }
  local copie="$CADDYFILE.avant-desinstallation-budget"
  cp -a "$CADDYFILE" "$copie"
  grep -vxF "$LIGNE_IMPORT" "$copie" > "$CADDYFILE" || true
  valider_et_recharger "$copie"
  rm -f "$CADDY_SITES"
  systemctl disable --now budget budget-test budget-update.timer budget-test-update.timer >/dev/null 2>&1 || true
  rm -f "$SYSTEMD/budget.service" "$SYSTEMD/budget-test.service"
  systemctl daemon-reload
  vert "Appli retirée. Données gardées dans $DIR_PROD/donnees et $DIR_TEST/donnees."
}

case "${1:-}" in
  installer)      cmd_installer ;;
  copier-donnees) cmd_copier_donnees ;;
  etat)           cmd_etat ;;
  desinstaller)   cmd_desinstaller ;;
  *) sed -n '3p;5,8p' "$0" | sed 's/^#  \{0,1\}//'; exit 1 ;;
esac
