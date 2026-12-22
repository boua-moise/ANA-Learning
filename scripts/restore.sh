#!/bin/sh
# Restaure une sauvegarde : sh scripts/restore.sh backups/fichier.dump  (REMPLACE les données actuelles)
set -eu
[ $# -eq 1 ] && [ -f "$1" ] || { echo "Usage : sh scripts/restore.sh backups/fichier.dump"; exit 1; }
printf 'Les données actuelles seront remplacées. Tapez OUI : '
read answer
[ "$answer" = "OUI" ] || exit 1
docker compose stop app
docker compose exec -T db pg_restore -U ana -d ana_learning --clean --if-exists --single-transaction < "$1"
docker compose start app
echo "Restauration terminée."
