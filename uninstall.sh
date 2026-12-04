#!/usr/bin/env bash
# Désinstallation de Linux Guardian.
#
# Par défaut, les données (historique, rapports) sont CONSERVÉES.
# Utilisez --purge pour les supprimer, --keep-service pour ne pas arrêter le service.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/linux-guardian"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/linux-guardian"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/linux-guardian"
BIN_DIR="$HOME/.local/bin"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

PURGE=0
KEEP_SERVICE=0
DRY_RUN=0
for argument in "$@"; do
  case "$argument" in
    --purge) PURGE=1 ;;
    --keep-service) KEEP_SERVICE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      echo "Usage : ./uninstall.sh [--purge] [--keep-service] [--dry-run]"
      echo "  --purge        supprime aussi l'historique SQLite et les rapports"
      echo "  --keep-service laisse le service systemd installé (arrêté)"
      exit 0 ;;
    *) echo "Option inconnue : $argument" >&2; exit 2 ;;
  esac
done

run() {
  if [ "$DRY_RUN" -eq 1 ]; then echo "[simulation] $*"; else "$@"; fi
}

echo "==> Désinstallation de Linux Guardian"

if [ "$KEEP_SERVICE" -eq 0 ]; then
  echo "==> Arrêt du service utilisateur"
  if [ "$DRY_RUN" -eq 0 ]; then
    systemctl --user stop linux-guardian.service 2>/dev/null || true
    systemctl --user disable linux-guardian.service 2>/dev/null || true
    rm -f "$SYSTEMD_USER_DIR/linux-guardian.service"
    systemctl --user daemon-reload 2>/dev/null || true
  else
    echo "[simulation] systemctl --user stop/disable linux-guardian.service"
  fi
  echo "    service arrêté et désactivé"
fi

echo "==> Suppression des lanceurs, de l'entrée de menu et de l'icône"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
run rm -f "$BIN_DIR/linux-guardian" "$BIN_DIR/linux-guardian-dashboard"
run rm -f "$APPLICATIONS_DIR/linux-guardian.desktop"
run rm -f "$ICON_DIR/linux-guardian.svg"
if [ "$DRY_RUN" -eq 0 ]; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
  gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "==> Retrait du raccourci de dictée"
if [ "$DRY_RUN" -eq 1 ]; then
  echo "[simulation] retrait du raccourci Super+T"
else
  "$PROJECT_DIR/bin/linux-guardian" shortcut --remove >/dev/null 2>&1 || true
  echo "    raccourci retiré (les autres raccourcis sont conservés)"
fi

echo "==> Retrait de la barre des tâches"
if [ "$DRY_RUN" -eq 1 ]; then
  echo "[simulation] retrait de linux-guardian.desktop de org.gnome.shell favorite-apps"
else
  python3 - <<'PYTHON' || true
import ast
import subprocess

entry = "linux-guardian.desktop"
try:
    current = subprocess.run(
        ["gsettings", "get", "org.gnome.shell", "favorite-apps"],
        capture_output=True, text=True, timeout=10, check=True,
    ).stdout.strip()
    favorites = list(ast.literal_eval(current.replace("@as ", "")))
except Exception:
    favorites = []
if entry in favorites:
    favorites.remove(entry)
    value = "[" + ", ".join("'" + item + "'" for item in favorites) + "]"
    subprocess.run(["gsettings", "set", "org.gnome.shell", "favorite-apps", value], check=True, timeout=10)
    print("    ✅ icône retirée de la barre des tâches")
else:
    print("    icône absente de la barre des tâches")
PYTHON
fi

if [ "$PURGE" -eq 1 ]; then
  echo "==> Suppression des données (--purge)"
  run rm -rf "$DATA_DIR" "$STATE_DIR"
  run rm -rf "$CONFIG_DIR"
  echo "    historique, rapports, journaux et configuration supprimés"
else
  echo "==> Données conservées : $DATA_DIR et $STATE_DIR"
  echo "    (relancez avec --purge pour les supprimer)"
fi

echo
echo "==> Désinstallation terminée. Le dossier du projet reste : $PROJECT_DIR"
echo "    Vous pouvez le supprimer manuellement si vous le souhaitez."
