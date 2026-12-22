#!/bin/sh
# Sauvegarde la base (installation Docker). À lancer depuis la racine du projet.
set -eu
mkdir -p backups
file="backups/ana_$(date +%Y%m%d_%H%M%S).dump"
docker compose exec -T db pg_dump -U ana -Fc ana_learning > "$file.tmp"
mv "$file.tmp" "$file"
echo "Sauvegarde : $file"
