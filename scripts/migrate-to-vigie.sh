#!/usr/bin/env bash
# Migration « Linux Guardian » -> « Vigie » : configuration, historique, modèles,
# service utilisateur et raccourci clavier.
#
# Rien n'est supprimé : les anciens dossiers sont déplacés, et une sauvegarde
# est faite si la destination contient déjà quelque chose.
#
#   bash scripts/migrate-to-vigie.sh --dry-run   # montre tout, ne touche à rien
#   bash scripts/migrate-to-vigie.sh             # applique
set -euo pipefail

DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

HOME_DIR="${HOME}"
PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${HOME_DIR}/.local/state/vigie-migration-${STAMP}"

say() { printf '%s\n' "$*"; }
act() {
    if [[ ${DRY_RUN} -eq 1 ]]; then
        say "  [simulation] $*"
    else
        say "  $*"
        eval "$@"
    fi
}

say "Migration vers Vigie — projet : ${PROJECT_DIR}"
[[ ${DRY_RUN} -eq 1 ]] && say "(mode simulation : rien n'est modifié)"

# 0. Ancien service : arrêté avant toute manipulation de données.
UNIT_DIR="${HOME_DIR}/.config/systemd/user"
if [[ -f "${UNIT_DIR}/linux-guardian.service" ]]; then
    act "systemctl --user disable --now linux-guardian.service || true"
fi

# 1. Dossiers XDG : configuration, données (modèles, base SQLite), état, cache.
for pair in "${HOME_DIR}/.config/linux-guardian:.config/vigie" \
            "${HOME_DIR}/.local/share/linux-guardian:.local/share/vigie" \
            "${HOME_DIR}/.local/state/linux-guardian:.local/state/vigie" \
            "${HOME_DIR}/.cache/linux-guardian:.cache/vigie"; do
    old="${pair%%:*}"; new="${HOME_DIR}/${pair##*:}"
    if [[ ! -d "${old}" ]]; then
        say "  rien à migrer pour ${old}"
        continue
    fi
    if [[ -d "${new}" ]] && [[ -n "$(find "${new}" -type f -print -quit 2>/dev/null)" ]]; then
        # La destination contient déjà des fichiers : sauvegarde puis fusion
        # sans écrasement (les données récentes de Vigie sont conservées).
        act "mkdir -p '${BACKUP_DIR}'"
        act "cp -a '${new}' '${BACKUP_DIR}/$(basename "${new}")-avant-fusion'"
        act "cp -a -n '${old}/.' '${new}/'"
        act "mv '${old}' '${old}.migre-${STAMP}'"
        say "  (fusion sans écrasement, ancien dossier conservé : ${old}.migre-${STAMP})"
    else
        # Destination vide (créée par un premier lancement) : on la remplace.
        act "find '${new}' -depth -type d -empty -delete 2>/dev/null || true"
        act "mkdir -p '$(dirname "${new}")'"
        act "mv '${old}' '${new}'"
    fi
done

# 2. Base SQLite : les fichiers portaient le nom de l'ancien produit.
DATA_DIR="${HOME_DIR}/.local/share/vigie"
if [[ -f "${DATA_DIR}/guardian.db" ]]; then
    act "mkdir -p '${BACKUP_DIR}'"
    act "cp -a '${DATA_DIR}/guardian.db' '${BACKUP_DIR}/guardian.db.sauvegarde'"
    act "mv '${DATA_DIR}/guardian.db' '${DATA_DIR}/vigie.db'"
    say "  historique SQLite conservé (guardian.db -> vigie.db)"
fi
if [[ -f "${DATA_DIR}/guardian.db-wal" ]]; then
    act "mv '${DATA_DIR}/guardian.db-wal' '${DATA_DIR}/vigie.db-wal'"
fi
if [[ -f "${DATA_DIR}/guardian.db-shm" ]]; then
    act "mv '${DATA_DIR}/guardian.db-shm' '${DATA_DIR}/vigie.db-shm'"
fi

# 3. Unité systemd : l'ancienne est retirée, la nouvelle installée.
act "rm -f '${UNIT_DIR}/linux-guardian.service' '${UNIT_DIR}/linux-guardian.service.tmp'"
act "mkdir -p '${UNIT_DIR}'"
act "sed 's|@PROJECT_DIR@|${PROJECT_DIR}|g' '${PROJECT_DIR}/systemd/vigie.service' > '${UNIT_DIR}/vigie.service'"
act "systemctl --user daemon-reload"
act "systemctl --user enable --now vigie.service"

# 4. Raccourci de dictée : la commande pointait vers bin/linux-guardian.
if command -v gsettings >/dev/null 2>&1; then
    for path in $(gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings | tr -d "[]',"); do
        current=$(gsettings get \
            "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:${path}" command 2>/dev/null || true)
        case "${current}" in
            *linux-guardian*)
                act "gsettings set 'org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:${path}' command '${PROJECT_DIR}/bin/vigie dictate --type --notify'"
                ;;
        esac
    done
fi

say ""
say "Terminé. Vérifications utiles :"
say "  ${PROJECT_DIR}/bin/vigie --version"
say "  systemctl --user status vigie.service"
say "  ${PROJECT_DIR}/bin/vigie doctor"
[[ ${DRY_RUN} -eq 1 ]] && say "(simulation : aucune modification réelle)"
