# Vigie

**Surveillance, diagnostic et protection d'un poste Linux** — Python 3, GTK 4 / libadwaita, systemd utilisateur, testé sur sur Ubuntu 24.04/Zorin OS 18.2, GNOME 46, Wayland).

**En clair :** Vigie surveille votre ordinateur et vous prévient **avant** qu'il ne se fige,
en nommant le logiciel qui pose problème. Tout reste sur votre machine.

Vigie observe en continu la mémoire, le swap, le processeur, le GPU Intel, les écrans, le stockage et les applications critiques (navigateurs, éditeurs, montage vidéo). Il alerte avant la saturation, n'applique que des corrections sans risque, et conserve une chronologie détaillée pour comprendre les blocages.

```bash
git clone https://github.com/FloDerail/vigie && cd vigie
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

## Vous n'êtes pas informaticien ? Commencez ici

**En une phrase :** Vigie regarde votre ordinateur en permanence et vous prévient
**avant** qu'il ne se fige, en vous disant quel logiciel pose problème.

### À quoi ça ressemble

Une fenêtre avec un anneau de santé et un score sur 100 (« État général : Bon,
score 88/100 », puis « À surveiller », « Dégradé », « Critique »), qui dit en une
phrase ce qui dégrade la machine. En
dessous : la mémoire et le swap, le processeur, le GPU Intel, l'état de vos trois
écrans, les plus gros consommateurs et l'historique des incidents. Tout est en
français, rien à configurer.

```bash
vigie dashboard      # ouvrir la fenêtre
```

### Installer en trois étapes

```bash
git clone https://github.com/FloDerail/vigie && cd vigie   # 1. récupérer
./install.sh                                               # 2. installer
vigie dashboard                                           # 3. regarder
```

Aucun mot de passe administrateur n'est demandé. Vigie s'installe dans votre
dossier personnel, démarre tout seul à l'ouverture de la session, et se
désinstalle par `./uninstall.sh`. Pour voir d'abord ce qui serait fait, sans
rien modifier : `./install.sh --dry-run`.

### Ce que Vigie ne fera jamais, même si vous le lui demandez

- supprimer un fichier personnel, un projet ou un montage vidéo ;
- fermer ou relancer **Drift** : il est seulement signalé, jamais touché ;
- tuer une application sans votre accord explicite ;
- redémarrer l'ordinateur, GNOME, le pilote graphique ou le noyau ;
- vider le cache mémoire « pour faire de la place » : ça ne libère rien d'utile ;
- envoyer quoi que ce soit sur Internet.

### Questions fréquentes

**Est-ce que mes données partent sur Internet ?**
Non. Vigie lit votre propre machine (`/proc`, journaux système) et écrit son
historique dans un fichier chez vous. La seule sortie possible est l'analyse par
un assistant que **vous** avez déjà installé, et elle est facultative.

**Faut-il être administrateur ?**
Non pour l'essentiel. Le mot de passe n'est demandé que pour deux gestes
précis, sur votre demande : activer le swap compressé (zram) ou vider le swap.

**Pourquoi mon écran s'est-il figé alors que Vigie tournait ?**
Quand la machine se bloque complètement, plus aucun logiciel ne répond — y
compris Vigie. C'est pour cela qu'il enregistre ses mesures en continu sur le
disque : après un redémarrage, `vigie blackbox --report` raconte ce qui se
passait dans les minutes d'avant.

**Qu'est-ce que la « boîte noire » ?**
Comme celle d'un avion : un relevé court et régulier (mémoire, swap, processeur,
trois plus gros logiciels) qui permet de comprendre un blocage après coup. Elle
ne contient aucun document, aucune adresse web complète, aucun mot de passe.

**Ça marche sur mon Zorin OS en Wayland ?**
Oui : c'est exactement la configuration sur laquelle Vigie est développé et
testé (trois écrans compris).

**Et la dictée vocale ?**
Elle vit dans une application séparée, **[Plume](https://github.com/FloDerail/plume)** :
les deux s'installent et fonctionnent indépendamment.

### Si quelque chose ne va pas

```bash
vigie check                 # état de santé complet, en clair
vigie dashboard             # la fenêtre
vigie settings              # les réglages
vigie blackbox --report     # ce qui s'est passé avant un blocage
```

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
| Voix | Annonces vocales d'alertes (speech-dispatcher) |
| Dictée vocale | Assurée par **[Plume](https://github.com/FloDerail/plume)**, application séparée : parole → texte écrit dans n'importe quelle fenêtre |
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
├── tests/                          # 108 tests unitaires
├── install.sh / uninstall.sh / update.sh
├── README.md
└── docs/COMMANDES.md
```

**Flux :** `MonitorEngine.collect()` → `Snapshot` → `RuleEngine.evaluate()` → alertes → SQLite + notifications ; état publié dans `~/.local/state/vigie/state.json` pour le tableau de bord (qui sait aussi fonctionner sans démon).

**Empreinte :** 20–25 Mio de RSS, cadence 5 s (2 s en anomalie), échantillons toutes les 30 s, `MemoryMax=256M` et `CPUQuota=20%` imposés par systemd.

---

## 4. Installation

```bash
git clone https://github.com/FloDerail/vigie && cd vigie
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

## 8. Dictée vocale : elle vit dans Plume

La dictée (parole → texte écrit partout, avec lecture de la phrase) est
désormais une application **séparée**, `Plume`, dans son propre dépôt. Vigie
garde son périmètre : mémoire, swap, CPU, GPU, écrans, disque, alertes, boîte
noire et récupération.

```bash
plume state        # micro, moteur Vosk, écriture, voix, raccourci
plume dictate      # dicter : écrit et prononce
```

Plume s'installe seul et fonctionne sans Vigie (et inversement).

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

## 9 bis. Préférences : régler la voix, les seuils et la protection

Tout se règle sans éditer un fichier : menu **⋮ → Préférences…** (ou `Ctrl + ,`, ou `Alt + P`).

| Page | Réglages |
|---|---|
| Général | fréquence de surveillance, intervalle des mesures, conservation de l'historique |
| Protection | corrections automatiques, mode simulation (DRY RUN), temporisation des alertes |
| Seuils d'alerte | mémoire, swap, processeur (l'avertissement reste toujours sous le seuil critique) |
| **Voix** | annonces vocales des alertes, gravité minimale, débit, volume, quota horaire |
| Assistant IA | activation, assistant utilisé, fenêtre d'historique, délai, lecture du résumé |

Chaque changement est enregistré immédiatement dans `~/.config/vigie/config.toml`. Une valeur incohérente est **refusée** (l'avertissement mémoire à 95 % alors que le critique est à 93 %) et la configuration reste intacte. La page Voix contient deux outils : **tester la voix** et l'état de **zram** (swap compressé). Les réglages de dictée ont rejoint Plume, qui a sa propre fenêtre : `plume gui`.

Les mêmes réglages existent en ligne de commande, pratique pour un serveur ou un script :

```bash
vigie settings                                   # tout afficher
vigie settings --json                             # sortie JSON
vigie settings --set voice.enabled=true voice.rate=-10 --restart
vigie settings --set thresholds.memory_warning=85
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

108 tests : configuration, base SQLite, détection de fuite, règles d'alerte, protections de récupération, nettoyage limité aux fichiers propres, classification des journaux, anonymisation, rendu HTML, pont IA, arrêt de processus (garde-fous, SIGTERM/SIGKILL), mises à jour (aucune installation), audit de démarrage, swap et zram, réglages, annonces vocales, boîte noire (instantanés sans donnée personnelle, rotation à deux fichiers, détection des trous, rapport), alerte « risque de gel » (un signal isolé reste silencieux, deux avertissent, trois passent en critique) et intégrité de la fenêtre de préférences (aucune méthode manquante, aucune commande destructrice).

Aucun test ne sature réellement la mémoire : les situations critiques utilisent des instantanés synthétiques.

Aucun test n'écrit dans votre configuration réelle : les réglages sont vérifiés sur des fichiers temporaires.

---

## 16. Licence et contributions

Distribué sous **GNU General Public License v3.0** (voir `LICENSE`). Les contributions sont bienvenues : ouvrez une *issue* pour décrire un blocage ou un faux positif, une *pull request* pour un correctif. Deux règles non négociables pour toute contribution : aucune action destructive automatique, et toute nouvelle capacité de surveillance documentée dans `README.md` et `docs/COMMANDES.md`.

```bash
git clone https://github.com/FloDerail/vigie && cd vigie
PYTHONPATH=. python3 -m unittest discover -s tests -v    # 108 tests, aucun privilège
```

Le projet n'envoie aucune donnée : pas de télémétrie, pas de compte, pas de clé d'API stockée. Les journaux et la base restent dans `~/.local/state/vigie/` et `~/.local/share/vigie/`.
