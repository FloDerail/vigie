# Documentation des commandes — Vigie

Toutes les commandes fonctionnent **sans privilège administrateur**.
Binaire : `vigie` (installé dans `~/.local/bin`) ou `./bin/vigie` depuis le projet.

```bash
vigie --help            # aide générale
vigie <commande> --help # aide d'une commande
```

---

## 1. Supervision

### `status`
État courant : score de santé, facteurs dégradants, mémoire, swap, CPU, GPU, écrans, disque, applications gourmandes.

```bash
vigie status
```

- Lit l'état publié par le démon s'il a moins de 30 secondes.
- Sinon, effectue une **mesure directe** (lecture seule) et l'indique clairement.

Extrait :

```
Vigie 1.0.0 — état publié il y a 2 s (PID 4123)
Corrections : activées
Santé      : À surveiller (74/100)
  · swap à 98 %
Mémoire    :  86.0 % — 13000 Mio utilisés, 2000 Mio disponibles
Swap       :  93.0 % — 1818 Mio (12 Kio/s)
```

### `watch`
Lance la surveillance au premier plan (c'est ce que fait le service systemd).

```bash
vigie watch                    # cadence normale
vigie watch --interval 10      # cadence personnalisée
vigie watch --dry-run          # aucune correction, tout est journalisé
vigie watch --verbose          # journalisation aussi sur la sortie d'erreur
```

Arrêt propre : `Ctrl+C` ou `SIGTERM`.

### `check`
Audit de compatibilité en lecture seule : Python, psutil, SQLite, session, pilote GPU, Mesa, écrans, outils, GTK. Code de sortie `0` si tout est conforme.

```bash
vigie check
```

---

## 2. Interface graphique

### `dashboard`
Ouvre le tableau de bord GTK 4 / libadwaita (compatible Wayland).

```bash
vigie dashboard
# ou, depuis le menu Applications :
vigie-dashboard
```

Menu **⋮** : Préférences… (`Ctrl + ,`), Analyser avec l'IA…, Annonces vocales, Rapport JSON, Dossier des rapports, Quitter.

Contenu : anneau de santé, cartes mémoire/swap/CPU/GPU avec courbes, températures et ventilation, état des trois écrans (connecteur, résolution, fréquence, actif/désactivé), applications gourmandes, alertes avec recommandations, historique des incidents et des actions.

Actions de l'en-tête :

| Élément | Effet |
|---|---|
| 🛡️ bouclier | active/désactive immédiatement les corrections automatiques |
| 💾 disquette | génère et ouvre un rapport HTML |
| ⋮ menu | rapport JSON, dossier des rapports, quitter |

Le tableau de bord fonctionne même si le démon est arrêté (mesure directe), et le signale.

---

## 3. Diagnostic

### `events`
Derniers événements enregistrés.

```bash
vigie events                      # 25 derniers
vigie events --limit 100
vigie events --severity critical  # critiques seulement
```

### `timeline`
Chronologie fusionnée : alertes internes + journaux noyau/session, sur une fenêtre donnée. C'est l'outil à utiliser pour comprendre ce qui a précédé un blocage.

```bash
vigie timeline --minutes 30
vigie timeline --minutes 120
```

### `report`
Rapport de diagnostic exportable.

```bash
vigie report                            # HTML, 24 h
vigie report --format json
vigie report --hours 6 --open
vigie report --hours 48 --format json --open
```

Sections : profil système, synthèse, recommandations, répartition des anomalies, chronologie, anomalies de journal, historique des démarrages (propre / non propre), note de confidentialité.

**Anonymisation** : URL, adresses de courriel et chemins `/home/<utilisateur>` sont neutralisés.

### `db-stats`
Statistiques de la base locale.

```bash
vigie db-stats
```

---

## 4. Sécurité et simulation

### `simulate`
Mode DRY RUN : affiche la configuration effective et **décrit** les actions de niveau 2 sans les exécuter.

```bash
vigie simulate
```

### `disable-corrections` / `enable-corrections`
Arrêt d'urgence immédiat des corrections automatiques (fichier `~/.local/state/vigie/CORRECTIONS_DISABLED`). Le démon applique le changement dès le cycle suivant.

```bash
vigie disable-corrections
vigie enable-corrections
```

### `notify-test`
Vérifie que les notifications bureau fonctionnent.

```bash
vigie notify-test
```

---

## 4 quater. Processus, mises à jour, mémoire, dictée

### `processes`
Liste les processus les plus gourmands (mémoire proportionnelle) et indique s'ils sont arrêtables.

```bash
vigie processes --limit 30
```

### `kill`
Arrêt manuel. **Simulation par défaut** : rien n'est envoyé sans `--yes`.

```bash
vigie kill 1234                 # montre ce qui serait fait
vigie kill 1234 --yes           # SIGTERM (fermeture propre)
vigie kill 1234 --force --yes   # SIGKILL (immédiat)
```

Refus systématiques : PID 1, threads du noyau, compositeur, bus système, PipeWire, parents de Vigie, Drift et GNOME Shell, processus en état `D`.

### `updates`
Détection en lecture seule des mises à jour apt, flatpak et snap.

```bash
vigie updates
vigie updates --json
```

Aucune installation, aucune élévation de privilège. Les commandes équivalentes sont affichées pour que vous les lanciez vous-même.

### `free`
Exécute l'entretien sans risque (fichiers propres à l'application) puis affiche la mémoire réelle : utilisée, disponible, **cache réutilisable**, swap.

```bash
vigie free
vigie free --dry-run
```

Le cache de pages n'est pas de la mémoire perdue ; `drop_caches` n'est jamais exécuté.

### `inject`
Écrit un texte au clavier dans la fenêtre focalisée (vérification de ydotool, hors dictée).

```bash
vigie inject "bonjour" --delay 5   # 5 s pour cliquer dans la fenêtre cible
```

| Point | Comportement |
|---|---|
| Prérequis | paquet `ydotool` + `sudo bash scripts/setup-ydotool.sh` (règle udev `uaccess`, sans sudo permanent) |
| Sécurité | refus dans les fenêtres Vigie, texte borné à 4 000 caractères, `shell=False` |
| Accents | la disposition réelle est lue (`xmodmap -pke`) et le texte est **traduit** dans la table américaine de `ydotool type` : « é » → `2`, « à » → `0`, « a » → `q` ; touches mortes composées (ê, â, ë), `— … ’` remplacés |
| Envoi | `ydotool type --key-delay N --file -`, texte traduit par l'entrée standard, `shell=False` |
| Limites | AltGr (`€ @ # { } | ~`) écrit en toutes lettres (« euros », « arobase ») ; majuscules accentuées (`É À Ç`) rendues par la lettre nue — les deux sont annoncés dans le résultat |
| Réglage | `dictation.keyboard_injection = false` désactive l'injection automatique pendant la dictée |

### `blackbox`
Boîte noire anti-gel : l'état du poste écrit en continu sur disque, pour
expliquer un blocage complet après redémarrage.

```bash
vigie blackbox               # état : activé, intervalle, taille, dernier instantané
vigie blackbox --tail 20     # 20 derniers instantanés (JSON, une ligne chacun)
vigie blackbox --report      # dernier gel : heure, durée du silence, état, 30 min d'avant
vigie blackbox --report --json
vigie blackbox --disable     # couper (vigie settings --restart pour appliquer)
```

| Point | Comportement |
|---|---|
| Contenu | mémoire, swap, pression PSI (mémoire/IO/CPU), charge, 3 plus gros processus (nom + Mio) |
| Confidentialité | jamais de contenu de document, d'URL, de titre de fenêtre ni de mot de passe |
| Volume | 5 s → ~300 octets par ligne ; deux fichiers de 8 Mio au maximum |
| Détection | un trou de plus de `blackbox.gap_seconds` (90 s) est un gel probable ; le service l'annonce une fois au redémarrage |
| Réglages | `blackbox.enabled`, `blackbox.interval_seconds`, `blackbox.max_megabytes`, `blackbox.gap_seconds` |

### `swap`
Diagnostic du swap : occupation, appareils, swappiness, **applications dont les pages y sont**, et vidage conditionnel (simulation par défaut).

```bash
vigie swap                      # état + 8 plus gros occupants + conseils
vigie swap --consumers 20       # classement complet
vigie swap --advice             # seulement les remèdes durables
vigie swap --drain              # simulation : montre swapoff/swapon, n'exécute rien
sudo vigie swap --drain --yes   # vidage réel (root), si la RAM libre suffit
```

| Option | Effet |
|---|---|
| `--consumers N` | nombre d'applications affichées (défaut 8) |
| `--drain` | prépare le vidage et explique le refus éventuel |
| `--yes` | exécute réellement `swapoff` puis `swapon` (root requis) |
| `--quiet` | masque les conseils |

Le vidage est **refusé** si la RAM disponible est inférieure à 1,5 × swap utilisé + 1 Gio, si le swap est un zram, ou s'il est déjà presque vide. Rien n'est automatique : le démon n'appelle jamais `swapoff`.

### `shortcut`
Raccourci de dictée : combinaison libre, vérification de la capture réelle par GNOME.

```bash
vigie shortcut                      # état actuel
vigie shortcut --auto               # installe la première combinaison réellement capturable
vigie shortcut --suggestions        # combinaisons proposées, avec « libre » ou « pris »
vigie shortcut --check "Super + H"  # conflit éventuel, sans rien installer
vigie shortcut --set "Super + H"    # installe, recharge GNOME, vérifie la capture
vigie shortcut --diagnose           # capture, micro, moteur, commande
vigie shortcut --remove             # retire l'entrée, sans toucher aux autres
```

| Point | Comportement |
|---|---|
| Normalisation | `super+t`, `Super + T`, `<Super>t` désignent la même combinaison |
| Conflit | une combinaison déjà utilisée par GNOME (`switch-applications`, `minimize`, média…) est refusée avant écriture |
| Capture | après installation, la cible `…MediaKeys.target` est redémarrée puis le journal est relu depuis **avant** le redémarrage : « capturée » ou « déjà prise par une autre application » |
| Rechargement | uniquement par `systemctl --user restart org.gnome.SettingsDaemon.MediaKeys.target` : l'unité refuse `start`/`stop` manuels, et tuer le processus couperait tous les raccourcis de la session |
| `--auto` | parcourt les combinaisons proposées, teste la capture réelle et garde la première qui fonctionne (`install.sh` l'utilise) |
| Trace | chaque dictée écrit une ligne dans `~/.local/state/vigie/dictation.log` (jamais le texte dicté) |

### `dictate`
Parole → texte, localement.

```bash
vigie dictate --state          # capture et moteurs détectés
vigie dictate --seconds 10     # enregistre puis transcrit
vigie dictate --ask --speak    # transcrit, interroge l'IA, prononce la réponse
vigie dictate --no-type        # transcrit et lit, sans écrire dans le champ actif
```

Chaque dictée est **livrée** (`vigie/delivery.py`) : le texte est écrit dans le champ actif (AT-SPI, puis injection clavier si l'application n'expose rien) et prononcé avec la voix de `[voice]`. Les deux échecs sont indépendants et toujours expliqués dans la sortie (`Écriture dans le champ actif : …` / `Lecture vocale : …`).

| Réglage | Effet |
|---|---|
| `dictation.type_into_field` | écrire ou non le texte dans le champ actif |
| `dictation.speak_transcript` | lire ou non la transcription (défaut `true`) |
| `dictation.spoken_punctuation` | transformer la ponctuation prononcée en signes (défaut `true`) |
| `dictation.keyboard_injection` | autoriser le repli clavier `ydotool` |

Ponctuation dictée : « virgule » → `,`, « point » / « point final » → `.`, « point d'interrogation » → `?`, « point d'exclamation » → `!`, « point-virgule » → `;`, « deux points » → `:`, « ouvrez/fermez la parenthèse » → `( )`, « ouvrez/fermez les guillemets » → `« »`, « nouvelle ligne » → saut de ligne, avec espaces insécables français et majuscule de phrase. Les expressions figées (« point de vue », « au point », « un point à voir ») ne sont pas touchées.

Aucun moteur n'est installé par défaut : la commande explique les options (whisper.cpp, vosk, openai-whisper) et attend votre accord.

---

### `settings`
Réglages sans éditer le fichier : voix, dictée, seuils, protection, assistant IA. Mêmes clés que la fenêtre **Préférences** (`Ctrl + ,`).

```bash
vigie settings                                  # toutes les valeurs, par page
vigie settings --json                           # sortie JSON
vigie settings --set voice.enabled=true         # activer les annonces vocales
vigie settings --set voice.min_severity=warning # annoncer aussi les avertissements
vigie settings --set dictation.bubble=false     # couper la bulle de dictée
vigie settings --set thresholds.memory.warn_percent=88 --restart
```

| Point | Comportement |
|---|---|
| Validation | une valeur hors bornes est ramenée à la borne, une incohérence (avertissement ≥ critique) est **refusée** et rien n'est écrit |
| Écriture | `~/.config/vigie/config.toml` immédiatement |
| Application | le service relit sa configuration au démarrage : `--restart` le fait tout de suite |
| Clés inconnues | refusées (`réglage inconnu : …`) |

## 4 ter. Analyse par un assistant IA

Aucune donnée ne part sans une action explicite. Les CLI déjà authentifiés sont réutilisés (aucune clé stockée).

```bash
vigie ai-providers                       # assistants détectés
vigie ask                                # question par défaut
vigie ask "pourquoi le gel ?"            # question libre
vigie ask --provider claude              # forcer un assistant
vigie ask --hours 12 --speak             # fenêtre plus large + résumé parlé
vigie ask --print-prompt                 # aperçu du prompt, envoi nul
```

| Option | Effet |
|---|---|
| `--provider` | `vibe`, `claude`, `gemini`, `ollama` (défaut `auto` : premier disponible) |
| `--hours` | fenêtre d'historique transmise |
| `--timeout` | délai maximal en secondes |
| `--speak` | prononce le résumé via speech-dispatcher |
| `--print-prompt` | affiche le prompt exact sans rien envoyer |

Comportement : si l'assistant choisi est en quota ou déconnecté, les suivants sont essayés (mode auto) et le motif est affiché ; la sortie est nettoyée des codes ANSI, tronquée à `ai.max_output_chars`, et enregistrée dans la table `actions`.

Tableau de bord : **⋮ → Analyser avec l'IA…** — question éditable, boutons « Copier », « Prononcer », « Voir le prompt ».

---

## 4 bis. Annonces vocales

Option **désactivée par défaut**, sans dépendance à installer (speech-dispatcher est déjà présent).

```bash
vigie voice-test    # annonce de test (français), même si l'option est coupée
vigie voice-on      # active les annonces d'alertes
vigie voice-off     # coupe immédiatement
```

Règles appliquées :

| Règle | Valeur par défaut |
|---|---|
| gravité minimale | `critical` |
| annonces simultanées | 1 seule (la plus grave du cycle) |
| temporisation | 120 s |
| quota | 6 par heure |
| longueur | ~180 caractères, coupés proprement |
| contenu | aucune URL, aucun chemin, aucun courriel, aucun emoji |
| langue / vitesse / volume | `fr`, 0, -10 (`voice.*` dans la configuration) |

Dans le tableau de bord : **⋮ → Annonces vocales**.

Contrôle direct des fichiers d'état :

```bash
ls ~/.local/state/vigie/ | grep VOICE     # VOICE_ENABLED ou VOICE_DISABLED
```

`VOICE_DISABLED` est prioritaire sur `VOICE_ENABLED` et sur `voice.enabled`.

---

## 5. Service systemd utilisateur

Aucun privilège administrateur n'est utilisé : unité dans `~/.config/systemd/user/`.

```bash
systemctl --user status  vigie.service
systemctl --user start   vigie.service
systemctl --user stop    vigie.service
systemctl --user restart vigie.service
systemctl --user disable vigie.service

journalctl --user -u vigie.service -n 50 --no-pager
journalctl --user -u vigie.service -f
```

Raccourci équivalent :

```bash
vigie service-status
```

Durcissement appliqué par l'unité : `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome=read-only` avec écriture limitée aux trois répertoires de l'application, `MemoryMax=256M`, `CPUQuota=20%`, `Nice=10`, `IOSchedulingClass=idle`.

---

## 6. Scripts du projet

| Script | Rôle | Options |
|---|---|---|
| `install.sh` | installation utilisateur complète, vérification des dépendances, service, entrée de menu, icône et épinglage dans la barre des tâches | `--dry-run`, `--no-service`, `--no-dock` |
| `uninstall.sh` | arrêt et suppression du service, lanceurs, entrée de menu, icône et épinglage ; données conservées par défaut | `--purge`, `--keep-service`, `--dry-run` |
| `setup-ydotool.sh` | accès à `/dev/uinput` pour l'utilisateur de la session locale (règle udev `uaccess`), prérequis de l'injection clavier ; rien n'est accordé aux autres comptes | `--dry-run` (sans root), `--revert` |
| `setup-zram.sh` | installe et active zram (swap compressé en RAM) : paquet `systemd-zram-generator`, `/etc/systemd/zram-generator.conf`, réglages `vm.swappiness`/`vm.page-cluster`, activation immédiate ; le swap disque reste en secours | `--dry-run` (sans root), `--revert` |
| `update.sh` | sauvegarde de la base, récupération git éventuelle, tests unitaires, redémarrage | — |

### Barre des tâches GNOME

L'icône est épinglée dans les favoris (`org.gnome.shell favorite-apps`) et affichée par l'extension `zorin-taskbar`. Actions disponibles :

| Action | Effet |
|---|---|
| clic gauche | ouvre le tableau de bord |
| clic droit → *Rapport de diagnostic (HTML)* | génère et ouvre le rapport 24 h |
| clic droit → *Mode simulation (terminal)* | affiche ce que le logiciel ferait, sans rien modifier |

Contrôle manuel :

```bash
gsettings get org.gnome.shell favorite-apps        # vérifier la présence de vigie.desktop
gtk-launch vigie                          # simuler un clic sur l'icône
```

---

## 7. Fichiers utilisés

| Chemin | Contenu |
|---|---|
| `~/.config/vigie/config.toml` | configuration |
| `~/.local/share/vigie/vigie.db` | historique SQLite (mesures, événements, incidents, actions) |
| `~/.local/share/vigie/reports/` | rapports JSON/HTML |
| `~/.local/share/vigie/tmp/` | fichiers temporaires propres à l'application |
| `~/.local/state/vigie/logs/vigie.log` | journal rotatif (2 × 5 Mio max) |
| `~/.local/state/vigie/state.json` | état partagé avec le tableau de bord |
| `~/.local/state/vigie/backups/` | sauvegardes de la base (mise à jour) |
| `~/.local/state/vigie/CORRECTIONS_DISABLED` | arrêt d'urgence des corrections |
| `~/.local/state/vigie/VOICE_ENABLED` / `VOICE_DISABLED` | état des annonces vocales |
| `~/.local/share/icons/hicolor/scalable/apps/vigie.svg` | icône personnalisée |

---

## 8. Tests

```bash
cd ~/vigie
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

175 tests couvrent : configuration et validation, base SQLite, détection de fuite par régression, règles d'alerte (mémoire, swap, CPU, GPU, disque, écrans, applications, blocages), protections de récupération (Drift intouchable, confirmation obligatoire, simulation sans effet), nettoyage limité aux fichiers de l'application, classification des journaux, anonymisation, rendu HTML, sérialisation des instantanés, annonces vocales (seuil, temporisation, quota, nettoyage du texte, priorité des fichiers d'état, et pont IA (détection de quota, repli entre assistants, anonymisation du prompt, nettoyage du fichier temporaire, troncature), arrêt de processus (garde-fous, SIGTERM/SIGKILL, simulation), mises à jour (analyse apt/flatpak/snap, aucune installation) dictée (détection des moteurs), disposition clavier (accents, majuscules, touches mortes, remplacements) , livraison (AT-SPI, repli clavier, parole indépendante), boîte noire (instantanés, rotation, trous, rapport, aucune donnée personnelle) et alerte « risque de gel ».

Aucun test ne sature réellement la mémoire : les situations critiques utilisent des instantanés synthétiques.
