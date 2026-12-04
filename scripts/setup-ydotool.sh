#!/usr/bin/env bash
# Accès au périphérique uinput pour ydotool, sans privilège permanent.
#
# ydotool 0.1.8 écrit des frappes clavier via /dev/uinput, réservé à root. Plutôt
# que d'accorder sudo sur ydotool (équivalent à donner le contrôle complet de la
# machine, y compris pour taper dans une invite de mot de passe), on applique la
# règle udev standard `uaccess` : seul l'utilisateur de la session locale active
# obtient l'accès, et rien n'est accordé aux autres comptes.
#
# Usage :
#   sudo bash scripts/setup-ydotool.sh            # installe la règle et vérifie
#   sudo bash scripts/setup-ydotool.sh --revert   # retire la règle
set -euo pipefail

RULE="/etc/udev/rules.d/60-uinput-uaccess.rules"
MODULE_CONF="/etc/modules-load.d/uinput.conf"
DRY_RUN=0
REVERT=0

for argument in "$@"; do
    case "$argument" in
        --dry-run) DRY_RUN=1 ;;
        --revert) REVERT=1 ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "Option inconnue : $argument" >&2; exit 2 ;;
    esac
done

run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "  [simulation] $*"
    else
        echo "  $*"
        "$@"
    fi
}

if [ "$(id -u)" -ne 0 ] && [ "$DRY_RUN" -eq 0 ]; then
    echo "Droits administrateur requis : sudo bash $0" >&2
    exit 1
fi

if ! command -v ydotool >/dev/null 2>&1; then
    echo "ydotool absent : installez-le d'abord (sudo apt install ydotool)" >&2
    exit 1
fi

if [ "$REVERT" -eq 1 ]; then
    echo "Retrait de l'accès uinput :"
    run rm -f "$RULE" "$MODULE_CONF"
    run udevadm control --reload-rules
    run udevadm trigger --subsystem-match=misc --sysname-match=uinput
    echo "Retiré. ydotool redeviendra inutilisable sans root."
    exit 0
fi

echo "=== ydotool : accès au périphérique uinput ==="

echo
echo "1. Module uinput au démarrage ($MODULE_CONF)"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "  [simulation] écriture de « uinput »"
else
    printf 'uinput\n' > "$MODULE_CONF"
    echo "  écrit"
fi
run modprobe uinput

echo
echo "2. Règle udev « uaccess » ($RULE)"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "  [simulation] KERNEL==\"uinput\", SUBSYSTEM==\"misc\", TAG+=\"uaccess\", OPTIONS+=\"static_node=uinput\""
else
    cat > "$RULE" <<'EOF'
# Accès à uinput pour l'utilisateur de la session locale active (ydotool).
# Aucun droit permanent : le périphérique reste réservé à root pour les autres.
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
EOF
    echo "  écrit"
fi
run udevadm control --reload-rules
run udevadm trigger --subsystem-match=misc --sysname-match=uinput

echo
echo "=== Vérification ==="
if [ "$DRY_RUN" -eq 1 ]; then
    echo "  (simulation : aucune modification effectuée)"
    exit 0
fi
ls -l /dev/uinput 2>/dev/null || echo "/dev/uinput absent : le module uinput n'est pas actif" >&2
for user in $(loginctl list-sessions --no-legend | awk '{print $3}' | sort -u); do
    if [ -n "$user" ] && [ "$user" != "root" ]; then
        if sudo -u "$user" test -w /dev/uinput 2>/dev/null; then
            echo "  $user : écriture sur /dev/uinput autorisée"
        else
            echo "  $user : écriture refusée (déconnexion/reconnexion nécessaire ?)" >&2
        fi
    fi
done
echo
echo "Retrait possible : sudo bash $0 --revert"
