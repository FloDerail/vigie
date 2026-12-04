# Vigie

**Surveillance, diagnostic et protection d'un poste Linux** — Python 3, GTK 4 / libadwaita, systemd utilisateur, testé sur un Lenovo ThinkPad E16 Gen 3 (Intel Core Ultra 5 226V, Intel Arc 130V, 16 Gio, Ubuntu 24.04/Zorin OS 18.2, GNOME 46, Wayland, trois écrans).

Vigie observe en continu la mémoire, le swap, le processeur, le GPU Intel, les écrans, le stockage et les applications critiques (navigateurs, éditeurs, montage vidéo). Il alerte avant la saturation, n'applique que des corrections sans risque, et conserve une chronologie détaillée pour comprendre les blocages.

```bash
git clone <votre-dépôt> vigie && cd vigie
./install.sh --dry-run     # vérifier ce qui serait fait
./install.sh               # installer (aucun privilège administrateur)
vigie dashboard
```

| | |
|---|---|
| Licence | GNU GPL v3 (`LICENSE`) |
| Prérequis | Linux, Python ≥ 3.11, `python3-gi`, GTK 4 + libadwaita, `psutil`, systemd utilisateur |
| Dépendances optionnelles | `speech-dispatcher` (voix), `vosk` + modèle français (dictée), un CLI d'IA déjà connecté (analyse) |
| Privilèges | aucun pour fonctionner ; `sudo` seulement pour zram ou pour vider le swap, sur votre demande |

---

## 1. Ce que le logiciel fait — et ce qu'il ne fait jamais

| Domaine | Détail |
|---|---|
| Mémoire | RAM utilisée/disponible, cache réutilisable, pression mémoire (PSI), OOM killer |
| Swap | Occupation, débit réel swap-in/swap-out, estimation de saturation |
| Processeur | Charge, fréquences, températures, ventilation, throttling |
| GPU Intel | Pilote `xe`, Mesa, fréquences GT, températures, erreurs et réinitialisations |
| Écrans | Connecteurs DRM, modes actifs réels via Mutter, fréquences, session Wayland/X11 |
| Stockage | Espace, débits, attente E/S, température et usure NVMe, erreurs noyau |
| Applications | Mémoire proportionnelle (PSS) par application, CPU, processus bloqués (état D), fuites mémoire par régression |
| Actions manuelles | Arrêt d'un processus (SIGTERM/SIGKILL) sur confirmation, avec garde-fous |
| Mises à jour | Détection apt / flatpak / snap, **lecture seule** |
| Boîte noire | Une ligne JSON toutes les 5 s sur disque (mémoire, swap, PSI, charge, 3 plus gros processus) : après un gel complet, `vigie blackbox --report` dit **quand** la machine a cessé de répondre et **dans quel état** |
| Alerte avant le gel | Plusieurs signaux faibles (swap saturé + pression mémoire + disque lent + mémoire quasi nulle) déclenchent **une** alerte claire, avec les coupables nommés |
| Dictée | Parole → texte locale (Vosk) : **écrit** dans l'éditeur actif et **prononce** la phrase — raccourci **Super + T** |
| Voix | Annonces vocales d'alertes (speech-dispatcher) |
| IA | Analyse du diagnostic par un assistant en ligne de commande (Vibe/Mistral, Claude, Gemini, Ollama) |
| Historique | SQLite local, rapports JSON et HTML anonymisés |

**Il ne fait jamais**, de sa propre initiative :

- supprimer un fichier personnel, un projet ou un montage Drift ;
- vider les caches ou les données des navigateurs ;
- exécuter `drop_caches` ;
- tuer un processus parce qu'il consomme de la RAM ;
- fermer Opera, Firefox, Claude Desktop ou Drift sans confirmation explicite ;
- fermer ou relancer **Drift** automatiquement ;
- redémarrer GNOME, Wayland, le pilote graphique, le noyau ou la machine ;
- installer un paquet ou une mise à jour, modifier le noyau, le BIOS/UEFI ;
- exécuter une commande shell construite à partir de données non fiables.

---

## 2. Configuration de référence (relevé réel lors du développement)

| Élément | Valeur constatée |
|---|---|
| Distribution | Zorin OS 18.2 (base Ubuntu 24.04 noble) |
| Noyau | 7.0.0-44-generic |
| Session | Wayland (`wayland-0`), GNOME 46 (`zorin:GNOME`) |
| Processeur | Intel Core Ultra 5 226V, 8 cœurs logiques |
| Mémoire | 15,2 Gio — swap 1,9 Gio (`/dev/dm-2`, LVM) |
| GPU | Intel Lunar Lake `8086:64a0`, pilote **xe**, Mesa **25.2.8** |
| Écrans | DP-5 (1920×1080 @ 60 Hz), HDMI-A-1 (1920×1080 @ 60 Hz), eDP-1 (1920×1200, désactivé) |
| Capteurs | `thinkpad` (CPU/GPU/ventilateurs), `coretemp`, `nvme`, `iwlwifi` |
| Audio | PipeWire + ALSA (`arecord`), micro numérique |
| Accessibilité | `toolkit-accessibility = true` (nécessaire à l'écriture dictée) |

**Constats de diagnostic relevés pendant l'audit :**

- **swap saturée** (1,9 Gio / 1,9 Gio) avec RAM à ~86 % : scénario typique d'un gel par épuisement mémoire ;
- **OOM killer actif** : 30 événements sur 3 jours, tuant `claude-desktop` et Opera ;
- **pression E/S élevée** (`io some avg300 ≈ 35 %`), cohérente avec un swap qui martèle le NVMe ;
- **démarrages non propres**, dont une session de 1 seconde — signature d'un arrêt brutal ;
- erreurs graphiques rares mais réelles : `xe … [CRTC:150:pipe A] DSB 0 poll error` ;
- eDP-1 connecté mais désactivé (3 écrans physiques, 2 actifs).

---

## 3. Architecture

```
vigie/
├── bin/
│   ├── vigie              # lanceur CLI
│   └── vigie-dashboard    # lanceur graphique
├── vigie/
│   ├── monitoring/                 # capteurs
│   │   ├── memory.py               # RAM, swap, PSI, OOM
│   │   ├── cpu.py                  # charge, fréquences, thermique, throttling
│   │   ├── gpu.py                  # pilote xe, Mesa, erreurs DRM
│   │   ├── displays.py             # connecteurs DRM + Mutter DisplayConfig
│   │   ├── disk.py                 # espace, débits, NVMe, erreurs E/S
│   │   ├── processes.py            # PSS par application, état D, sonde D-Bus
│   │   └── engine.py               # orchestration + score de santé
│   ├── analysis/                   # tendances (fuites) et règles d'alerte
│   ├── recovery/                   # actions sûres uniquement
│   ├── diagnostics/                # journaux, chronologie, rapports
│   ├── notifications/              # notify-send + annonces vocales
│   ├── dashboard/                  # interface GTK 4 / libadwaita (3 vues)
│   ├── ai.py                       # pont vers les assistants en ligne de commande
│   ├── process_control.py          # arrêt de processus avec garde-fous
│   ├── updates.py                  # mises à jour en lecture seule
│   ├── dictation.py                # parole → texte (Vosk local)
│   ├── typing.py                   # écriture AT-SPI dans le champ actif
│   ├── delivery.py                 # dictée : écrit puis prononce
│   ├── injection.py                # frappes clavier ydotool (repli)
│   ├── keymap.py                   # disposition réelle → codes de touches
│   ├── shortcuts.py                # raccourci clavier GNOME (Super+T)
│   ├── hud.py                      # bulle d'état (fenêtre flottante ou notification)
│   ├── bubble_overlay.py           # fenêtre POPUP XWayland, sans vol de focus
│   ├── database.py                 # SQLite (WAL)
│   ├── config.py                   # configuration TOML
│   ├── daemon.py                   # boucle de surveillance
│   └── cli.py                      # commandes
├── config/default.toml             # configuration de référence commentée
├── systemd/vigie.service  # service utilisateur durci
├── share/                          # icône + entrée de menu
├── tests/                          # 175 tests unitaires
├── install.sh / uninstall.sh / update.sh
├── README.md
└── docs/COMMANDES.md
```

**Flux :** `MonitorEngine.collect()` → `Snapshot` → `RuleEngine.evaluate()` → alertes → SQLite + notifications ; état publié dans `~/.local/state/vigie/state.json` pour le tableau de bord (qui sait aussi fonctionner sans démon).

**Empreinte :** 20–25 Mio de RSS, cadence 5 s (2 s en anomalie), échantillons toutes les 30 s, `MemoryMax=256M` et `CPUQuota=20%` imposés par systemd.

---

## 4. Installation

```bash
git clone <votre-dépôt> vigie && cd vigie
./install.sh                 # installation utilisateur complète
./install.sh --dry-run       # montre ce qui serait fait
./install.sh --no-service    # sans service systemd
./install.sh --no-dock       # sans épinglage dans la barre des tâches
./install.sh --no-shortcut   # sans raccourci de dictée (Super+T)
./install.sh --with-zram     # propose et installe zram (swap compressé en RAM)
./install.sh --no-zram       # ne propose pas zram
```

### Paquet installable (Debian, Ubuntu, Zorin)

```bash
bash scripts/build-deb.sh                 # construit dist/vigie_1.0.0_all.deb
sudo dpkg -i dist/vigie_1.0.0_all.deb     # installe /usr/bin/vigie
systemctl --user daemon-reload
systemctl --user enable --now vigie.service
```

Le paquet ne démarre **rien** au niveau système : le service reste utilisateur.
`README.en.md` sert de page d'accueil pour un public international.

`install.sh` **propose** zram à la fin (question `[o/N]`), ne l'impose jamais, et rappelle la commande si vous refusez. Aucune modification système n'a lieu sans ce choix explicite.

Aucun privilège administrateur. Crée :

| Chemin | Rôle |
|---|---|
| `~/.config/vigie/config.toml` | configuration |
| `~/.local/share/vigie/vigie.db` | historique SQLite |
| `~/.local/share/vigie/reports/` | rapports JSON/HTML |
| `~/.local/share/vigie/models/` | modèle vocal Vosk (66 Mio, hors ligne) |
| `~/.local/share/vigie/venv/` | environnement Python isolé (vosk) |
| `~/.local/state/vigie/` | journaux, état, sauvegardes |
| `~/.local/bin/vigie*` | lanceurs |
| `~/.local/share/applications/…desktop` | entrée de menu + actions rapides |
| `~/.local/share/icons/…/vigie.svg` | icône (barre des tâches) |
| `~/.config/systemd/user/vigie.service` | service de session |

L'icône est épinglée dans la barre des tâches : clic gauche = tableau de bord, clic droit = rapport de diagnostic ou mode simulation.

---

## 5. Tableau de bord : trois vues

| Vue | Contenu |
|---|---|
| **Surveillance** | anneau de santé, mémoire/swap/CPU/GPU avec courbes, températures, trois écrans, applications gourmandes, alertes, incidents |
| **Mémoire** | répartition (utilisée, disponible, cache réutilisable, swap), 10 processus les plus gourmands avec **Terminer** / **Forcer**, explication honnête du cache |
| **Système** | mises à jour disponibles (apt/flatpak/snap), entretien sans risque, dictée vocale, accès à l'analyse IA |

### Arrêter une application

| Bouton | Signal | Effet |
|---|---|---|
| **Terminer** | SIGTERM | fermeture propre : l'application peut sauvegarder |
| **Forcer** | SIGKILL | arrêt immédiat, **données non sauvegardées perdues** |

Confirmation obligatoire. Refus systématiques : PID 1, threads du noyau, `systemd`, `gnome-shell`, `mutter`, `Xorg`/`Xwayland`, bus D-Bus, PipeWire, GDM, les parents de Vigie, lui-même, **Drift**, et tout processus en état `D`. Chaque arrêt est journalisé (`actions`).

### Libérer de la mémoire

Le cache de pages n'est pas de la mémoire perdue : Linux le rend instantanément. `drop_caches` dégrade les performances et n'est **jamais** exécuté. Les actions proposées ne touchent qu'aux fichiers de Vigie ; les vrais leviers sont la fermeture d'applications et zram (désormais installé).

### Swap saturé : diagnostic, pas de « vidage permanent »

Un swap plein n'est pas réglable à un pourcentage : il contient des pages réellement sorties de la RAM. Le vider (`swapoff`) oblige à les relire **en mémoire vive** ; si la RAM libre manque, la machine part en boucle d'échange et fige — le blocage même que Vigie doit prévenir. Il n'existe donc aucun réglage qui maintienne durablement le swap à 50 % : les pages reviennent au premier manque de RAM.

`vigie swap` répond aux trois questions utiles :

```bash
vigie swap                 # occupation, appareils, qui occupe le swap
vigie swap --consumers 15  # classement complet des applications
vigie swap --drain         # simulation : montre la commande et refuse si c'est risqué
sudo vigie swap --drain --yes   # vidage réel, uniquement si le plan l'autorise
```

| Garantie | Détail |
|---|---|
| Refus motivé | vidage refusé si RAM disponible < 1,5 × swap utilisé + 1 Gio (« relire 1,9 Gio de swap demanderait 3,8 Gio, il n'y en a que 1,8 ») |
| Simulation par défaut | `--drain` sans `--yes` n'exécute rien et affiche `swapoff` / `swapon` |
| Jamais automatique | le démon n'appelle jamais `swapoff` : seule une commande explicite peut le faire, avec `sudo` |
| zram protégé | sur un swap compressé, le vidage est refusé : aucun gain de RAM, du CPU en plus |
| Responsable nommé | l'alerte de saturation cite l'application qui détient le plus de pages (ex. « chrome en détient 613 Mio ») |

Remèdes durables, jamais appliqués sans votre accord :

| Remède | État sur cette machine |
|---|---|
| **zram** (swap compressé en RAM, zstd, aucune écriture SSD) | **installé le 4 déc.** — `/dev/zram0`, 7,6 Gio, priorité 100 ; swap total 9,5 Gio |
| `vm.swappiness = 100`, `vm.page-cluster = 0` | appliqués (recommandés avec zram) |
| swap disque d'origine (1,9 Gio) | conservé en secours, priorité -1 |
| plafond de swap par application | à votre demande : `systemd-run --user --scope -p MemorySwapMax=512M opera` |

Script réversible : `sudo bash scripts/setup-zram.sh --revert` retire zram et rend les réglages d'origine.

---

## 6. Protection à trois niveaux

**Niveau 1 — Alerte** : notification native, ressource et application responsables, recommandation, enregistrement. Temporisation de 10 minutes par alerte, escalation immédiate si la gravité augmente.

**Niveau 2 — Correction douce (automatique)** : nettoyage de ses propres temporaires, rotation de ses journaux, élagage de son historique, réduction de sa propre mémoire, collecte de diagnostic. Tout est journalisé ; le mode simulation n'exécute rien.

**Niveau 3 — Récupération (restreinte)** : détection d'un processus bloqué (état `D`), sonde D-Bus fiable uniquement, arrêt propre sur confirmation, relance automatique désactivée par défaut. **Drift et GNOME Shell sont protégés dans le code.**

Arrêt d'urgence des corrections : case « bouclier » du tableau de bord, ou `vigie disable-corrections`.

---

## 7. Diagnostic des blocages

- `journalctl -k` et `journalctl --user`, classification : `oom`, `gpu`, `wayland`, `display`, `disk`, `thermal`, `crash`, `suspend`, `memory` ;
- déduplication par signature avec compteur d'occurrences ;
- **chronologie fusionnée** : `vigie timeline --minutes 30` ;
- **détection des arrêts non propres** (absence d'extinction systemd, session < 2 min) ;
- rapports JSON/HTML **anonymisés** (URL, courriels, chemins personnels neutralisés).

Un gel total du noyau ne peut pas être corrigé par un service Python : il sert à l'**expliquer** après redémarrage.

### La boîte noire anti-gel

Le démon écrit un instantané minuscule (moins de 300 octets) dans
`~/.local/state/vigie/blackbox.jsonl` toutes les 5 secondes, et le fait tourner
sur deux fichiers de 8 Mio : une heure de gel tient dans 3 Mio. Si la machine se
fige complètement, le dernier instantané est la seule trace survivante.

```bash
vigie blackbox                # l'enregistrement est-il actif, à quelle fréquence
vigie blackbox --tail 20      # les 20 derniers instantanés (JSON)
vigie blackbox --report       # dernier gel : heure, silence, état, 30 min d'avant
vigie blackbox --disable      # couper l'enregistrement (redémarrer le service)
```

Au redémarrage, le service **retrouve le trou** dans le journal, l'explique dans
la chronologie et propose le rapport. Contenu : mémoire, swap, pression PSI,
charge, 3 plus gros processus (nom + Mio), et rien d'autre — jamais de contenu de
document, d'URL, de titre de fenêtre ni de mot de passe.

### L'alerte « risque de gel »

Une alerte n'est pas émise sur un seul indicateur, mais sur leur combinaison :

| Signal | Seuil par défaut |
|---|---|
| swap occupé | ≥ 70 % |
| pression mémoire (`some avg10`) | ≥ 25, ou `full avg10` ≥ 5 |
| pression disque (`some avg10`) | ≥ 40 |
| mémoire disponible | ≤ 8 % |

Deux signaux → avertissement, trois → critique, avec les deux plus gros
consommateurs nommés et le conseil d'enregistrer le travail en cours. Réglable
dans `[thresholds.freeze]`.

---

## 8. Dictée vocale — comme Windows + H

**Moteur installé** : Vosk, modèle français (`vosk-model-small-fr-0.22`, 66 Mio), dans `~/.local/share/vigie/venv`. **100 % hors ligne** : l'audio ne quitte jamais la machine, le fichier temporaire est effacé.

| Élément | État |
|---|---|
| Capture | `arecord` (ALSA), repli `pw-record` (PipeWire) |
| Reconnaissance | Vosk français, local |
| Écriture | **AT-SPI** : insertion directe dans le champ qui a le focus |
| Raccourci | testé à l'installation (`shortcut --auto`), personnalisable ensuite |

```bash
vigie dictate                 # enregistre puis écrit dans le champ actif
vigie dictate --target        # quel champ recevrait le texte ?
vigie dictate --state         # micro, moteur, interpréteur
vigie dictate --ask --speak   # transcrit, interroge l'IA, prononce la réponse
```

**Aucune durée imposée** : vous parlez aussi longtemps que vous voulez. L'écoute s'arrête d'elle-même **1,2 s après votre dernier mot** (`dictation.silence_seconds`), et abandonne si rien n'est dit pendant 8 s (`dictation.start_timeout_seconds`). Le seuil de parole est calibré sur le bruit ambiant de la pièce, sans réglage manuel. Un plafond de sécurité optionnel existe (`dictation.max_seconds`, `0` = aucune limite).

**Bulle d'état** : dès le raccourci, une petite bulle apparaît **au centre, en bas de l'écran principal** (`dictation.bubble_anchor = "bas"`, ou `"haut"`), et la transcription **s'affiche au fil de l'eau** — « « bonjour ceci est un test » » — puis le texte final. La reconnaissance est continue : le fichier audio n'est plus décodé une seconde fois après l'arrêt.

C'est une **fenêtre flottante XWayland de type `POPUP`**, pas une notification : le compositeur ne la gère pas, elle ne prend donc ni le focus ni l'activation, et le texte continue de partir dans votre champ. C'est aussi le seul moyen d'être visible quand « Ne pas déranger » est actif — **c'était le cas sur votre système** (`show-banners = false`), ce qui rendait les notifications muettes. Désactivable avec `dictation.bubble = false` ; sans XWayland, Vigie retombe automatiquement sur une notification native.

**Changer de raccourci** : une combinaison peut être refusée par GNOME même absente de ses schémas, parce qu'une autre application la garde — le journal affiche alors `Failed to grab accelerator`. Vigie rechargera le service par sa cible systemd, puis relira le journal pour **vérifier la capture réelle** avant d'annoncer que c'est prêt.

```bash
vigie shortcut --auto                 # essaie les combinaisons et garde la première qui marche
vigie shortcut --suggestions          # combinaisons proposées, conflits GNOME affichés
vigie shortcut --check "Super + H"    # conflit connu, sans installer
vigie shortcut --set "Ctrl + Alt + D" # installer et vérifier la capture
vigie shortcut --diagnose             # service, capture, micro, moteur, commande
```

Deux règles internes, apprises à la dure : le rechargement passe par `org.gnome.SettingsDaemon.MediaKeys.target` (l'unité refuse `start`/`stop` manuels) et **on ne tue jamais `gsd-media-keys`** — `Restart=on-failure` ne relance pas un arrêt propre, ce qui couperait volume, luminosité et tous les raccourcis de la session.

Même réglage dans **Préférences → Voix et dictée → Combinaison de dictée** (liste proposée avec « libre / pris », ou saisie libre `Super + H`, `Ctrl+Alt+D`). Les combinaisons déjà utilisées par GNOME sont refusées avant toute écriture.

**Ponctuation dictée** : les mots prononcés deviennent des signes — « virgule » `,`, « point » `.`, « point final » `.`, « point d'interrogation » `?`, « point d'exclamation » `!`, « point-virgule » `;`, « deux points » `:`, « ouvrez/fermez la parenthèse » `( )`, « ouvrez/fermez les guillemets » `« »`, « nouvelle ligne » retour à la ligne — avec les espaces insécables du français et une majuscule en début de phrase. Les expressions figées sont épargnées : « un point de vue », « au point », « il reste un point à voir ». Réglage : `dictation.spoken_punctuation` (défaut `true`).

**Sécurité de l'écriture** : le texte n'est inséré que si un champ éditable a réellement le focus dans la fenêtre active ; jamais dans un champ deviné, jamais dans Vigie. Sinon le texte reste affiché pour copie manuelle. Le contrôle porte sur le **nom de l'application**, jamais sur le titre : un terminal affichant « >> Vigie system monitor » ou un onglet Firefox « Vigie - GitHub » restent utilisables.

**Où le texte arrive réellement** (AT-SPI, sans injecter de frappes clavier) :

| Application | Écriture directe | Détail |
|---|---|---|
| Éditeurs GTK (Text Editor, gedit), champs GTK | oui | insertion au curseur |
| Firefox | oui, si un champ a le focus | arbre visité sans limite de 4 000 nœuds |
| Chrome, Chromium, Opera, Brave, Electron | après activation de l'accessibilité | `chrome://accessibility` → « Global accessibility mode » ; sinon l'application n'expose aucun champ (message explicite dans la sortie) |
| Terminaux (VTE, GNOME Terminal) | non | un terminal n'expose pas de champ modifiable : le texte reste affiché pour copie |
| Écriture réellement universelle | **ydotool installé** | `injection.py` écrit de vraies frappes clavier dans la fenêtre focalisée : terminaux, Chromium sans accessibilité, Electron |

**Injection clavier (ydotool)** — pour les applications qui n'exposent aucun champ :

```bash
sudo apt install ydotool                 # paquet officiel Ubuntu/Zorin
sudo bash scripts/setup-ydotool.sh       # règle udev « uaccess » : accès à /dev/uinput
                                         # pour l'utilisateur de la session locale SEULEMENT
vigie inject "test d'écriture" --delay 5   # vérifier : 5 s pour cliquer dans la cible
```

Aucun `sudo` permanent n'est accordé à `ydotool` (cela reviendrait à donner le contrôle complet du clavier, y compris pour taper dans une invite de mot de passe) : l'accès vient d'une règle udev `TAG+="uaccess"`, révocable par `sudo bash scripts/setup-ydotool.sh --revert`. L'injection est refusée dans les fenêtres de Vigie et le texte est borné à 4 000 caractères. `ydotool 0.1.8` frappe en **table américaine** : sur un clavier français, « é » devient « 2 » et « a » devient « q ». `keymap.py` lit donc la disposition réelle (`xmodmap -pke`) et **traduit le texte** avant de le transmettre par stdin à `ydotool type` : « é » → `2`, « à » → `0`, « a » → `q`, « B » → `B`, les lettres à touche morte (ê, â, ë, ï…) sont composées touche morte + lettre, et `— … ’ « »` sont remplacés par `- ... ' " "`. Vérifié sur cette machine : « Voilà l'été à Zürich, garçon ! » ressort **exactement** ainsi dans un éditeur.

Deux limites assumées, signalées dans le message de résultat : les caractères qui exigent **AltGr** (`€ @ # { } | ~`) sont écrits en toutes lettres (« euros », « arobase »…) et les **majuscules accentuées** (`É À Ç Ê`) passent par la lettre nue (`E A C E`). Désactivable par `dictation.keyboard_injection = false`.

**La dictée parle et écrit** : après la transcription, `delivery.py` écrit le texte (AT-SPI, puis clavier si l'application n'expose aucun champ) **et** le prononce avec la voix configurée dans `[voice]` (langue, débit, volume). L'écriture et la parole sont indépendantes : si un éditeur refuse le texte, la phrase est quand même lue, et inversement. Réglages : `dictation.speak_transcript` (défaut `true`, case « Lire la transcription à voix haute ») et `dictation.type_into_field`. Le fichier d'état `VOICE_DISABLED` ne coupe que les annonces d'alertes, pas la lecture d'une dictée. Dans le tableau de bord, la livraison a lieu pendant que la fenêtre visée a encore le focus : aucune fenêtre de Vigie ne le vole.

**Limites honnêtes** : les applications sans `EditableText` AT-SPI (certains terminaux, quelques applications Electron) ne reçoivent le texte que par l'injection clavier. Le raccourci `Voicy` (`<Super>0x1c`) trouvé sur votre système ne fonctionne pas — Voicy n'est pas installé.

---

## 9. Analyse assistée par un assistant IA

Réutilise vos CLI déjà authentifiés (**aucune clé d'API stockée**) : Vibe/Mistral, Claude Code, Gemini CLI, Ollama en local.

```bash
vigie ai-providers
vigie ask "pourquoi ma session a-t-elle figé ?"
vigie ask --hours 12 --speak
vigie ask --print-prompt      # aperçu exact, rien n'est envoyé
```

| Garantie | Détail |
|---|---|
| Aucun appel automatique | seule la commande `ask` ou le bouton du tableau de bord envoie |
| Données anonymisées | profil, volumes, 40 derniers événements, 15 anomalies, 5 démarrages — double nettoyage |
| Consignes imposées | 250 mots, 3 blocs, **interdiction** de proposer `drop_caches`, un kill ou un redémarrage de session |
| Coût borné | `--max-turns 2 --max-price 0.15`, `--time-limit`, délai global |
| Repli | si un assistant est en quota, le suivant est essayé |

> Si un CLI est en quota, `auto` passe au suivant : l'analyse reste possible sans configuration.

---

## 9 bis. Préférences : régler la voix, la dictée et les seuils

Tout se règle sans éditer un fichier : menu **⋮ → Préférences…** (ou `Ctrl + ,`, ou `Alt + P`).

| Page | Réglages |
|---|---|
| Général | fréquence de surveillance, intervalle des mesures, conservation de l'historique |
| Protection | corrections automatiques, mode simulation (DRY RUN), temporisation des alertes |
| Seuils d'alerte | mémoire, swap, processeur (l'avertissement reste toujours sous le seuil critique) |
| **Voix et dictée** | annonces vocales, gravité minimale, débit, volume, quota horaire, bulle de dictée, écriture AT-SPI, ponctuation dictée, lecture de la transcription, silence de fin, plafond |
| Assistant IA | activation, assistant utilisé, fenêtre d'historique, délai, lecture du résumé |

Chaque changement est enregistré immédiatement dans `~/.config/vigie/config.toml`. Une valeur incohérente est **refusée** (l'avertissement mémoire à 95 % alors que le critique est à 93 %) et la configuration reste intacte. La page Voix contient aussi trois outils : **tester la voix**, **installer/retirer le raccourci Super + T**, et l'état de zram.

Les mêmes réglages existent en ligne de commande, pratique pour un serveur ou un script :

```bash
vigie settings                                   # tout afficher
vigie settings --json                             # sortie JSON
vigie settings --set voice.enabled=true voice.rate=-10 --restart
vigie settings --set dictation.silence_seconds=1.5
```

Le service relit sa configuration au démarrage : `--restart` l'applique immédiatement.

---

## 10. Configuration (`~/.config/vigie/config.toml`)

| Clé | Défaut | Rôle |
|---|---|---|
| `general.interval_seconds` | 5 | cadence normale |
| `general.fast_interval_seconds` | 2 | cadence en anomalie |
| `general.sample_interval_seconds` | 30 | écriture des mesures |
| `general.retention_days` | 14 | conservation |
| `protection.auto_corrections` | true | corrections de niveau 2 |
| `protection.dry_run` | false | simulation globale |
| `thresholds.memory.warn_percent` | 85 | seuil mémoire |
| `thresholds.memory.critical_percent` | 93 | seuil critique |
| `thresholds.swap.critical_percent` | 85 | swap critique |
| `thresholds.process.leak_slope_mb_per_min` | 40 | seuil de fuite |
| `display.expected_screens` | 3 | écrans attendus |
| `recovery.never_auto_restart` | Drift, GNOME Shell | intouchables |
| `ai.provider` | auto | `vibe`, `claude`, `gemini`, `ollama` |
| `voice.enabled` | false | annonces vocales |
| `voice.min_severity` | critical | gravité annoncée |
| `dictation.silence_seconds` | 1.2 | silence qui termine la dictée |
| `dictation.start_timeout_seconds` | 8 | abandon si aucune parole |
| `dictation.max_seconds` | 0 | plafond (0 = illimité, garde-fou 10 min) |
| `dictation.silence_threshold` | 0 | seuil de parole (0 = calibré) |
| `dictation.type_into_field` | true | écriture AT-SPI |
| `dictation.vosk_model` | modèle installé | chemin du modèle |
| `dictation.punctuate` | true | majuscule et point final |
| `dictation.bubble` | true | bulle d'état pendant la dictée |

---

## 11. Commandes principales

```bash
vigie status | check | dashboard
vigie processes [--limit 30]
vigie kill <PID> [--force] [--yes]
vigie updates [--json]
vigie free [--dry-run]
vigie swap [--drain [--yes]]
vigie events --severity warning
vigie timeline --minutes 60
vigie report --hours 24 --format html --open
vigie simulate | disable-corrections | enable-corrections
vigie settings [--set clé=valeur] [--restart]
vigie inject "texte" [--delay 5]
vigie dictate | shortcut --status
vigie ask "question" | ai-providers
vigie voice-test | voice-on | voice-off
```

Détail complet : [`docs/COMMANDES.md`](docs/COMMANDES.md).

---

## 12. Validation longue durée

```bash
systemctl --user status vigie.service
watch -n 30 'vigie status'          # pendant 3 h minimum d'usage réel
vigie report --hours 6 --format html --open
vigie timeline --minutes 30
```

À analyser : évolution mémoire/swap, croissance par application, erreurs `xe`, pression E/S, incidents OOM, arrêts non propres.

**Aucune validation ne vaut sur quelques minutes** : il faut plusieurs heures avec les trois écrans, Opera, Firefox, Claude Desktop et Drift.

---

## 12 bis. Migration depuis l'ancien nom « Linux Guardian »

Le logiciel s'appelait « Linux Guardian » jusqu'à la version 1.0. Le renommage
complet est automatisé, sans perte : configuration, modèles de dictée, base
SQLite (renommée `guardian.db` → `vigie.db`), unité systemd remplacée et
raccourci de dictée repointé.

```bash
bash scripts/migrate-to-vigie.sh --dry-run   # montre chaque action
bash scripts/migrate-to-vigie.sh             # applique
```

Une sauvegarde est déposée dans `~/.local/state/vigie-migration-<date>/` si la
destination contenait déjà des fichiers ; aucun ancien dossier n'est supprimé.

## 13. Mise à jour et désinstallation

```bash
./update.sh              # sauvegarde la base, récupère les sources, teste, redémarre
./uninstall.sh           # retire service, lanceurs, menu, icône, raccourci (données conservées)
./uninstall.sh --purge   # supprime aussi historique, rapports et configuration
```

---

## 14. Dépannage

| Symptôme | Solution |
|---|---|
| Service inactif | `journalctl --user -u vigie.service -n 50 --no-pager` |
| Aucune notification | `vigie notify-test` |
| Tableau de bord muet | `vigie check` (GTK 4 + libadwaita) |
| Dictée sans effet | `vigie dictate --target` (champ détecté ?) puis `dictate --state` |
| Raccourci inactif | `vigie shortcut --diagnose`, puis `--auto` ; le journal nomme la touche refusée : `journalctl --user -u org.gnome.SettingsDaemon.MediaKeys` |
| Service de touches arrêté | `systemctl --user restart org.gnome.SettingsDaemon.MediaKeys.target` (jamais `killall gsd-media-keys`) |
| Savoir si le raccourci a agi | `~/.local/state/vigie/dictation.log` (déclenchement, capture, transcription — sans le texte) |
| Voix absente | `vigie voice-test` (`spd-say` requis) |
| Analyse IA en échec | `vigie ai-providers`, puis `ask --print-prompt` |

---

## 15. Tests

```bash
cd ~/vigie && PYTHONPATH=. python3 -m unittest discover -s tests -v
```

175 tests : configuration, base SQLite, détection de fuite, règles d'alerte, protections de récupération, nettoyage limité aux fichiers propres, classification des journaux, anonymisation, rendu HTML, pont IA, arrêt de processus (garde-fous, SIGTERM/SIGKILL), mises à jour (aucune installation), dictée (moteurs, ponctuation dictée), écriture AT-SPI (ciblage strict du focus), clavier (disposition AZERTY, accents, majuscules, remplacements), livraison (écriture puis parole), boîte noire (instantanés sans donnée personnelle, rotation à deux fichiers, détection des trous, rapport) et alerte « risque de gel » (un signal isolé reste silencieux, deux avertissent, trois passent en critique).

Aucun test ne sature réellement la mémoire : les situations critiques utilisent des instantanés synthétiques.

Aucun test n'écrit dans votre configuration réelle : les réglages sont vérifiés sur des fichiers temporaires.

---

## 16. Licence et contributions

Distribué sous **GNU General Public License v3.0** (voir `LICENSE`). Les contributions sont bienvenues : ouvrez une *issue* pour décrire un blocage ou un faux positif, une *pull request* pour un correctif. Deux règles non négociables pour toute contribution : aucune action destructive automatique, et toute nouvelle capacité de surveillance documentée dans `README.md` et `docs/COMMANDES.md`.

```bash
git clone <votre-dépôt> vigie && cd vigie
PYTHONPATH=. python3 -m unittest discover -s tests -v    # 175 tests, aucun privilège
```

Le projet n'envoie aucune donnée : pas de télémétrie, pas de compte, pas de clé d'API stockée. Les journaux et la base restent dans `~/.local/state/vigie/` et `~/.local/share/vigie/`.
