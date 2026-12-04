#!/usr/bin/env bash
# Installation de zram : swap compressé en RAM, pour un portable 16 Gio.
#
# Ce script fait exactement quatre choses :
#   1. installe `systemd-zram-generator` (dépôt officiel Ubuntu/Zorin) ;
#   2. crée /etc/systemd/zram-generator.conf : zram de la moitié de la RAM, zstd ;
#   3. règle swappiness=100 et page-cluster=0 (recommandé avec zram) ;
#   4. démarre l'appareil zram immédiatement, sans redémarrage.
#
# Ce script ne fait PAS : supprimer le swap disque existant (il reste en secours),
# toucher aux fichiers personnels, modifier le noyau, redémarrer la machine.
#
# Usage :
#   sudo bash scripts/setup-zram.sh             # installe et active
#   sudo bash scripts/setup-zram.sh --dry-run   # affiche, ne modifie rien
#   sudo bash scripts/setup-zram.sh --revert    # revient à l'état d'avant
set -euo pipefail

ZRAM_CONF="/etc/systemd/zram-generator.conf"
SYSCTL_CONF="/etc/sysctl.d/99-linux-guardian-zram.conf"
DRY_RUN=0
REVERT=0

for argument in "$@"; do
    case "$argument" in
        --dry-run) DRY_RUN=1 ;;
        --revert) REVERT=1 ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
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
    echo "Droits administrateur requis : sudo bash $0   (ou --dry-run pour simuler)" >&2
    exit 1
fi

echo "=== zram : swap compressé en RAM ==="

if [ "$REVERT" -eq 1 ]; then
    echo "Retour en arrière :"
    run swapoff /dev/zram0 || true
    run rm -f "$ZRAM_CONF" "$SYSCTL_CONF"
    run systemctl daemon-reload
    run sysctl -w vm.swappiness=60
    echo "zram retiré. Le swap disque d'origine reste en place."
    exit 0
fi

RAM_MB=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
ZRAM_MB=$((RAM_MB / 2))
echo "RAM détectée : ${RAM_MB} Mio → zram proposé : ${ZRAM_MB} Mio (compressé, zstd)"

echo
echo "1. Paquet systemd-zram-generator"
if dpkg -s systemd-zram-generator >/dev/null 2>&1; then
    echo "  déjà installé"
else
    run apt-get update -qq
    run apt-get install -y systemd-zram-generator
fi

echo
echo "2. Configuration $ZRAM_CONF"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "  [simulation] écriture de [zram0] zram-size = min(ram / 2, 8192), compression zstd"
else
    cat > "$ZRAM_CONF" <<EOF
# Géré par Linux Guardian — swap compressé en RAM.
# Le swap disque reste déclaré en secours si la compression ne suffit pas.
[zram0]
zram-size = min(ram / 2, 8192)
compression-algorithm = zstd
EOF
    echo "  écrit"
fi

echo
echo "3. Réglages noyau $SYSCTL_CONF"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "  [simulation] vm.swappiness = 100, vm.page-cluster = 0"
else
    cat > "$SYSCTL_CONF" <<EOF
# Avec zram, échanger vers la RAM compressée est peu coûteux : on échange plus tôt.
vm.swappiness = 100
# Une seule page par opération d'échange : moins de lectures inutiles.
vm.page-cluster = 0
EOF
    sysctl --system >/dev/null
    echo "  appliqué"
fi

echo
echo "4. Activation immédiate"
run systemctl daemon-reload
run systemctl start systemd-zram-setup@zram0.service || true

echo
echo "=== Vérification ==="
if [ "$DRY_RUN" -eq 0 ]; then
    zramctl || true
    echo
    swapon --show || true
    echo
    if [ -e /dev/zram0 ]; then
        echo "zram actif : les pages sortantes sont compressées en RAM (aucune écriture SSD)."
    else
        echo "zram absent : consultez « systemctl status systemd-zram-setup@zram0.service »." >&2
        exit 1
    fi
    echo
    echo "Retour en arrière possible à tout moment :"
    echo "  sudo bash $0 --revert"
else
    echo "  (simulation : aucune modification effectuée)"
fi
