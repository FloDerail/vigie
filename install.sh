#!/usr/bin/env bash
# Installation de Linux Guardian dans le répertoire personnel.
#
# Aucun privilège administrateur n'est requis. Les seules modifications sont :
#   * ~/.config/linux-guardian/config.toml        (configuration)
#   * ~/.local/share/linux-guardian/              (base SQLite, rapports)
#   * ~/.local/state/linux-guardian/              (journaux, état)
#   * ~/.local/bin/linux-guardian[-dashboard]     (liens vers les lanceurs)
#   * ~/.local/share/applications/…desktop        (entrée de menu)
#   * ~/.config/systemd/user/linux-guardian.service (service utilisateur)
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/linux-guardian"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/linux-guardian"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/linux-guardian"
BIN_DIR="$HOME/.local/bin"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

DRY_RUN=0
NO_SERVICE=0
NO_DOCK=0
NO_SHORTCUT=0
NO_ZRAM=0
WITH_ZRAM=0
for argument in "$@"; do
  case "$argument" in
    --dry-run) DRY_RUN=1 ;;
    --no-service) NO_SERVICE=1 ;;
    --no-dock) NO_DOCK=1 ;;
    --no-shortcut) NO_SHORTCUT=1 ;;
    --with-zram) WITH_ZRAM=1 ;;
    --no-zram) NO_ZRAM=1 ;;
    -h|--help)
      echo "Usage : ./install.sh [--dry-run] [--no-service] [--no-dock] [--with-zram|--no-zram]"
      echo "  --dry-run      affiche les actions sans rien modifier"
      echo "  --no-service   n'installe pas le service systemd utilisateur"
      echo "  --no-dock      n'épingle pas l'icône dans la barre des tâches GNOME"
      echo "  --no-shortcut  n'enregistre pas le raccourci de dictée (Super+T)"
      echo "  --with-zram    installe zram (swap compressé en RAM) sans poser la question"
      echo "  --no-zram      ne propose pas zram"
      exit 0 ;;
    *) echo "Option inconnue : $argument" >&2; exit 2 ;;
  esac
done

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[simulation] $*"
  else
    "$@"
  fi
}

echo "==> Linux Guardian — installation"
echo "    projet      : $PROJECT_DIR"
echo "    configuration : $CONFIG_DIR"
echo "    données     : $DATA_DIR"
if [ "$DRY_RUN" -eq 1 ]; then echo "    MODE SIMULATION : aucune modification ne sera appliquée"; fi
echo

# --- 1. vérification des dépendances ---------------------------------------
echo "==> Vérification des dépendances"
for module in psutil sqlite3 tomllib; do
  if ! python3 -c "import $module" >/dev/null 2>&1; then
    echo "    ⚠️  module Python manquant : $module" >&2
    case "$module" in
      psutil) echo "        installez-le avec : sudo apt install python3-psutil" >&2 ;;
    esac
    MISSING=1
  else
    echo "    ✅ $module"
  fi
done
if ! python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" >/dev/null 2>&1; then
  echo "    ⚠️  tableau de bord indisponible (GTK 4 + libadwaita)" >&2
  echo "        installez avec : sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" >&2
else
  echo "    ✅ GTK 4 + libadwaita"
fi
if [ "${MISSING:-0}" -eq 1 ]; then
  echo
  echo "Installation interrompue : une dépendance obligatoire est absente." >&2
  echo "Aucune modification n'a été effectuée." >&2
  exit 1
fi

# --- 2. répertoires --------------------------------------------------------
echo
echo "==> Création des répertoires"
run mkdir -p "$CONFIG_DIR" "$DATA_DIR" "$STATE_DIR/logs" "$DATA_DIR/reports" "$BIN_DIR"

# --- 3. configuration ------------------------------------------------------
echo
echo "==> Configuration"
if [ -f "$CONFIG_DIR/config.toml" ]; then
  echo "    configuration existante conservée : $CONFIG_DIR/config.toml"
else
  run cp "$PROJECT_DIR/config/default.toml" "$CONFIG_DIR/config.toml"
  echo "    configuration installée : $CONFIG_DIR/config.toml"
fi

# --- 4. lanceurs -----------------------------------------------------------
echo
echo "==> Lanceurs"
run chmod +x "$PROJECT_DIR/bin/linux-guardian" "$PROJECT_DIR/bin/linux-guardian-dashboard"
run ln -sf "$PROJECT_DIR/bin/linux-guardian" "$BIN_DIR/linux-guardian"
run ln -sf "$PROJECT_DIR/bin/linux-guardian-dashboard" "$BIN_DIR/linux-guardian-dashboard"
echo "    $BIN_DIR/linux-guardian"
echo "    $BIN_DIR/linux-guardian-dashboard"

# --- 5. entrée de menu et icône -------------------------------------------
echo
echo "==> Entrée de menu GNOME et icône"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
run mkdir -p "$APPLICATIONS_DIR" "$ICON_DIR"
run cp "$PROJECT_DIR/share/icons/linux-guardian.svg" "$ICON_DIR/linux-guardian.svg"
run chmod 644 "$ICON_DIR/linux-guardian.svg"
if [ "$DRY_RUN" -eq 0 ]; then
  sed "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
      "$PROJECT_DIR/share/linux-guardian.desktop" > "$APPLICATIONS_DIR/linux-guardian.desktop"
else
  echo "[simulation] génération de $APPLICATIONS_DIR/linux-guardian.desktop"
fi
if [ "$DRY_RUN" -eq 0 ]; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
  gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi
echo "    $APPLICATIONS_DIR/linux-guardian.desktop"
echo "    $ICON_DIR/linux-guardian.svg"

# --- 5 bis. épinglage dans la barre des tâches ----------------------------
if [ "$NO_DOCK" -eq 1 ]; then
  echo "    barre des tâches : ignorée (--no-dock)"
elif [ "$DRY_RUN" -eq 1 ]; then
  echo "[simulation] épinglage de linux-guardian.desktop dans org.gnome.shell favorite-apps"
else
  python3 - "$PROJECT_DIR" <<'PYTHON' || echo "    ⚠️  épinglage impossible (session GNOME non détectée)"
import ast
import subprocess
import sys

entry = "linux-guardian.desktop"
try:
    current = subprocess.run(
        ["gsettings", "get", "org.gnome.shell", "favorite-apps"],
        capture_output=True, text=True, timeout=10, check=True,
    ).stdout.strip()
except Exception:
    sys.exit(1)

favorites = []
if current:
    try:
        favorites = list(ast.literal_eval(current.replace("@as ", "")))
    except (ValueError, SyntaxError):
        favorites = []
if entry not in favorites:
    favorites.append(entry)
    value = "[" + ", ".join("'" + item + "'" for item in favorites) + "]"
    subprocess.run(
        ["gsettings", "set", "org.gnome.shell", "favorite-apps", value],
        check=True, timeout=10,
    )
    print("    ✅ icône épinglée dans la barre des tâches")
else:
    print("    icône déjà présente dans la barre des tâches")
PYTHON
fi

# --- 6. service systemd utilisateur ---------------------------------------
echo
if [ "$NO_SERVICE" -eq 1 ]; then
  echo "==> Service systemd : ignoré (--no-service)"
else
  echo "==> Service systemd utilisateur (aucun privilège administrateur)"
  run mkdir -p "$SYSTEMD_USER_DIR"
  sed "s|%h/linux-guardian|$PROJECT_DIR|g; s|%h/|$HOME/|g" \
      "$PROJECT_DIR/systemd/linux-guardian.service" > "$SYSTEMD_USER_DIR/linux-guardian.service.tmp"
  run mv "$SYSTEMD_USER_DIR/linux-guardian.service.tmp" "$SYSTEMD_USER_DIR/linux-guardian.service"
  run systemctl --user daemon-reload
  run systemctl --user enable linux-guardian.service
  if [ "$DRY_RUN" -eq 0 ]; then
    systemctl --user restart linux-guardian.service
    sleep 2
    if systemctl --user is-active --quiet linux-guardian.service; then
      echo "    ✅ service actif et démarré avec la session"
    else
      echo "    ⚠️  le service n'est pas actif ; consultez :" >&2
      echo "        journalctl --user -u linux-guardian.service -n 40 --no-pager" >&2
    fi
  fi
fi

# --- 6 bis. raccourci de dictée -------------------------------------------
echo
if [ "$NO_SHORTCUT" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
  echo "==> Raccourci de dictée (combinaison testée sur cette machine)"
  "$PROJECT_DIR/bin/linux-guardian" shortcut --auto 2>/dev/null | sed 's/^/    /' || \
    "$PROJECT_DIR/bin/linux-guardian" shortcut --set "Ctrl + Alt + H" 2>/dev/null | sed 's/^/    /' || true
else
  echo "==> Raccourci de dictée : ignoré"
fi

# --- 6 ter. zram : proposé, jamais imposé ---------------------------------
echo
ZRAM_SETUP="$PROJECT_DIR/scripts/setup-zram.sh"
if [ "$NO_ZRAM" -eq 1 ]; then
  echo "==> zram : ignoré (--no-zram)"
elif [ ! -f "$ZRAM_SETUP" ]; then
  echo "==> zram : script absent, étape ignorée"
elif [ -e /dev/zram0 ]; then
  echo "==> zram : déjà actif (/dev/zram0) — rien à faire"
elif [ "$DRY_RUN" -eq 1 ]; then
  echo "==> zram : option disponible (swap compressé en RAM)"
  echo "    [simulation] sudo bash $ZRAM_SETUP"
else
  echo "==> zram (optionnel, réversible) : swap compressé en RAM, aucune écriture SSD"
  echo "    Utile quand la mémoire vive est juste : la pression mémoire ne sature plus le disque."
  answer="n"
  if [ "$WITH_ZRAM" -eq 1 ]; then
    answer="o"
  elif [ -t 0 ] && [ -t 1 ]; then
    read -r -p "    Installer zram maintenant ? (mot de passe administrateur) [o/N] " answer || answer="n"
  fi
  case "$answer" in
    o|O|y|Y)
      if command -v pkexec >/dev/null 2>&1; then
        pkexec bash "$ZRAM_SETUP" || echo "    ⚠️  zram non installé (annulé ou échec)" >&2
      else
        sudo bash "$ZRAM_SETUP" || echo "    ⚠️  zram non installé (annulé ou échec)" >&2
      fi
      ;;
    *)
      echo "    ignoré — installation possible plus tard :"
      echo "      sudo bash $ZRAM_SETUP        (retour en arrière : --revert)"
      ;;
  esac
fi

# --- 7. vérification -------------------------------------------------------
echo
echo "==> Vérification de l'installation"
if [ "$DRY_RUN" -eq 0 ]; then
  "$PROJECT_DIR/bin/linux-guardian" check | sed 's/^/    /' || true
else
  echo "    [simulation] ./bin/linux-guardian check"
fi

echo
echo "==> Terminé."
echo "    Tableau de bord : linux-guardian dashboard   (ou menu Applications → Linux Guardian)"
echo "    État            : linux-guardian status"
echo "    Simulation      : linux-guardian simulate"
echo "    Rapport         : linux-guardian report --format html --open"
echo "    Réglages        : linux-guardian settings   (ou menu ⋮ → Préférences…)"
echo "    Désinstallation : $PROJECT_DIR/uninstall.sh"
