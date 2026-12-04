#!/usr/bin/env bash
# Mise à jour simple de Vigie.
#
# 1. arrêt du service, 2. sauvegarde de la base, 3. récupération des sources
# (si le projet est un dépôt git), 4. tests, 5. redémarrage du service.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/vigie"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/vigie"
BACKUP_DIR="$STATE_DIR/backups"

cd "$PROJECT_DIR"

echo "==> Mise à jour de Vigie"

echo "==> Sauvegarde de l'historique"
mkdir -p "$BACKUP_DIR"
if [ -f "$DATA_DIR/vigie.db" ]; then
  stamp="$(date +%Y%m%d-%H%M%S)"
  cp "$DATA_DIR/vigie.db" "$BACKUP_DIR/vigie-$stamp.db"
  echo "    $BACKUP_DIR/vigie-$stamp.db"
  # Ne conserver que les 5 dernières sauvegardes.
  ls -1t "$BACKUP_DIR"/vigie-*.db 2>/dev/null | tail -n +6 | xargs -r rm -f
else
  echo "    aucune base à sauvegarder"
fi

if [ -d "$PROJECT_DIR/.git" ]; then
  echo "==> Récupération des sources (git)"
  git -c pull.rebase=false pull --ff-only
else
  echo "==> Projet non versionné : remplacez simplement le dossier par la nouvelle version."
fi

echo "==> Exécution des tests"
if [ -d "$PROJECT_DIR/tests" ]; then
  PYTHONPATH="$PROJECT_DIR" python3 -m unittest discover -s "$PROJECT_DIR/tests" -q
fi

echo "==> Redémarrage du service"
if systemctl --user is-enabled --quiet vigie.service 2>/dev/null; then
  systemctl --user restart vigie.service
  sleep 2
  systemctl --user is-active --quiet vigie.service \
    && echo "    ✅ service actif" \
    || echo "    ⚠️  service inactif : journalctl --user -u vigie.service -n 40"
else
  echo "    service non installé (lancez ./install.sh)"
fi

echo
echo "==> Mise à jour terminée (version $(PYTHONPATH="$PROJECT_DIR" python3 -c 'import vigie; print(vigie.__version__)'))"
