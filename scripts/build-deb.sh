#!/usr/bin/env bash
# Construit un paquet Debian/Ubuntu/Zorin installable : aucune compilation,
# aucun privilège pour construire, `sudo dpkg -i` pour installer.
#
#   bash scripts/build-deb.sh            # => dist/vigie_<version>_all.deb
#
# Le paquet installe le code dans /usr/lib/vigie et une commande /usr/bin/vigie.
# Le service reste **utilisateur** : il est activé par `systemctl --user`, jamais
# au niveau système, et rien n'est démarré à l'installation.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(PYTHONPATH="${PROJECT_DIR}" python3 -c 'from vigie import __version__; print(__version__)')"
ARCH="all"
NAME="vigie"
BUILD_DIR="${PROJECT_DIR}/build/${NAME}_${VERSION}_${ARCH}"
DIST_DIR="${PROJECT_DIR}/dist"

echo "Construction de ${NAME} ${VERSION}"
rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}/DEBIAN" \
         "${BUILD_DIR}/usr/lib/${NAME}" \
         "${BUILD_DIR}/usr/bin" \
         "${BUILD_DIR}/usr/share/applications" \
         "${BUILD_DIR}/usr/lib/systemd/user" \
         "${BUILD_DIR}/usr/share/doc/${NAME}"

# 1. Code de l'application (sans tests, sans caches).
cp -a "${PROJECT_DIR}/vigie" "${BUILD_DIR}/usr/lib/${NAME}/"
cp -a "${PROJECT_DIR}/config" "${BUILD_DIR}/usr/lib/${NAME}/"
find "${BUILD_DIR}/usr/lib/${NAME}" -name "__pycache__" -type d -prune -exec rm -rf {} +

# 2. Commande /usr/bin/vigie (PYTHONPATH vers /usr/lib/vigie).
cat > "${BUILD_DIR}/usr/bin/${NAME}" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="/usr/lib/vigie${PYTHONPATH:+:${PYTHONPATH}}"
exec python3 -m vigie.cli "$@"
WRAPPER
chmod 0755 "${BUILD_DIR}/usr/bin/${NAME}"

# 3. Entrée de menu, service utilisateur, documentation.
sed "s|@PROJECT_DIR@|/usr/lib/${NAME}|g" "${PROJECT_DIR}/share/vigie.desktop" \
    > "${BUILD_DIR}/usr/share/applications/${NAME}.desktop"
sed -e "s|%h/vigie/bin/vigie|/usr/bin/${NAME}|g" -e "s|%h/vigie|/usr/lib/${NAME}|g" \
    "${PROJECT_DIR}/systemd/vigie.service" \
    > "${BUILD_DIR}/usr/lib/systemd/user/${NAME}.service"
cp "${PROJECT_DIR}/README.md" "${BUILD_DIR}/usr/share/doc/${NAME}/README.fr.md"
[[ -f "${PROJECT_DIR}/README.en.md" ]] && cp "${PROJECT_DIR}/README.en.md" "${BUILD_DIR}/usr/share/doc/${NAME}/README.en.md"
cp "${PROJECT_DIR}/LICENSE" "${BUILD_DIR}/usr/share/doc/${NAME}/copyright"

# 4. Métadonnées Debian.
INSTALLED_SIZE="$(du -sk --exclude=DEBIAN "${BUILD_DIR}" | cut -f1)"
cat > "${BUILD_DIR}/DEBIAN/control" <<CONTROL
Package: ${NAME}
Version: ${VERSION}
Section: admin
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= 3.10), python3-psutil, python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: ydotool, speech-dispatcher, lm-sensors, zram-tools
Maintainer: Vigie <vigie@localhost>
Description: Vigie — surveillance et protection d'un poste Linux
 Surveille la mémoire, le swap, le processeur, le GPU Intel et les applications
 pour prévenir les ralentissements et les gels. Écrit une boîte noire sur disque
 afin de comprendre un blocage complet après le redémarrage, alerte avant la
 saturation, et propose une dictée vocale locale (Vosk) qui écrit et parle.
 .
 Le service est utilisateur : aucune tâche n'est lancée au niveau système.
CONTROL

cat > "${BUILD_DIR}/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
cat <<'TXT'
Vigie est installé. Pour l'activer pour votre compte (aucun privilège root) :
    systemctl --user daemon-reload
    systemctl --user enable --now vigie.service
    vigie doctor          # vérifie capteurs, GPU, dictée, boîte noire
    vigie dashboard       # ouvre le tableau de bord
TXT
exit 0
POSTINST
chmod 0755 "${BUILD_DIR}/DEBIAN/postinst"

cat > "${BUILD_DIR}/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
# Le service utilisateur est arrêté chez chaque utilisateur au retrait du paquet.
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now vigie.service 2>/dev/null || true
fi
exit 0
PRERM
chmod 0755 "${BUILD_DIR}/DEBIAN/prerm"

# 5. Construction.
mkdir -p "${DIST_DIR}"
if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb --build --root-owner-group "${BUILD_DIR}" "${DIST_DIR}/${NAME}_${VERSION}_${ARCH}.deb" >/dev/null
    echo "Paquet prêt : ${DIST_DIR}/${NAME}_${VERSION}_${ARCH}.deb"
    echo "Installation : sudo dpkg -i ${DIST_DIR}/${NAME}_${VERSION}_${ARCH}.deb"
else
    echo "dpkg-deb absent : arborescence préparée dans ${BUILD_DIR}" >&2
    exit 1
fi
