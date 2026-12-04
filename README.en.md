# Vigie — watch over your Linux machine

**Vigie** (French for *the lookout*) monitors memory, swap, CPU, Intel GPU and your
applications, warns you **before** the machine freezes, and records a **black box**
on disk so a hard freeze can finally be explained after a reboot.

- Local only: no account, no API key, no telemetry.
- User-level: a `systemd --user` unit, no root daemon, no kernel or driver change.
- Honest about limits: it never kills an app for using RAM, never runs
  `drop_caches`, never restarts GNOME, Wayland or your GPU driver.

## Not a programmer? Start here

**In one sentence:** Vigie watches your machine and warns you **before** it
freezes, naming the program responsible.

```bash
git clone https://github.com/FloDerail/vigie && cd vigie
./install.sh --dry-run     # show every change first
./install.sh               # user-level install, no admin password
vigie dashboard            # open the window
```

The window shows a health ring with a score out of 100, then memory, swap, CPU,
Intel GPU, your three screens, the biggest memory users and past incidents.
Everything is in French. `./uninstall.sh` removes it.

**What it will never do**, even if asked: delete a personal file, close or
restart **Drift**, kill an app without your consent, reboot the machine, GNOME,
the GPU driver or the kernel, run `drop_caches`, or send anything over the
network.

**Frequently asked:** *Does anything leave my machine?* No. *Do I need admin
rights?* Only for two optional actions: zram (compressed swap) and dropping swap.
*Why did it freeze while Vigie was running?* When the machine locks up, nothing
runs, Vigie included — that is what the black box is for: `vigie blackbox
--report` after the reboot tells what happened in the minutes before.
*Does it work on Zorin OS with Wayland and three screens?* That is the exact
setup it is developed and tested on.

## What it does

| Feature | Detail |
|---|---|
| Monitoring | RAM, swap, PSI pressure, CPU, Intel Arc/Xe GPU, displays, disk, temperatures |
| Freeze warning | several weak signals (saturated swap + memory pressure + slow IO) raise one clear alert before the freeze |
| **Black box** | a 300-byte JSON line every 5 s on disk: after a hard freeze, `vigie blackbox --report` shows when the machine stopped answering and what it was doing |
| Dashboard | GTK 4 / libadwaita, three screens, French UI, the 10-second "why is it slow?" answer |
| Dictation | lives in a separate app, **[Plume](https://github.com/FloDerail/plume)**: speech becomes text in any window |
| History | SQLite, searchable timeline, HTML/JSON diagnostic report |
| Safety | dry-run mode, every action logged, Drift and unsaved work never touched |

## Install

```bash
# 1. From the package (recommended)
sudo dpkg -i vigie_1.0.0_all.deb
systemctl --user daemon-reload
systemctl --user enable --now vigie.service
vigie check

# 2. From the sources, no root at all
git clone https://github.com/FloDerail/vigie && cd vigie
./install.sh --dry-run     # show every change first
./install.sh
```

`install.sh` only writes inside your home: `~/.config/vigie`,
`~/.local/share/vigie`, `~/.local/state/vigie`, `~/.local/bin/vigie`.

## First commands

```bash
vigie                     # one-shot status
vigie dashboard           # graphical dashboard
vigie blackbox            # is the black box recording?
vigie blackbox --report   # what happened before the last freeze
vigie check              # sensors, GPU, dictation, permissions
vigie dictate             # speech to text (shortcut: Super + T)
vigie swap --advice       # why is swap full, what helps for real
```

## Requirements

Python 3.10+, `python3-psutil`, GTK 4 + libadwaita. Optional: `ydotool` (typing in
terminals and Chromium), `speech-dispatcher` (voice), `lm-sensors`,
`zram-tools`, Vosk + French model for dictation.

Developed and tested on Ubuntu 24.04 / Zorin OS 18.2, GNOME 46 and Wayland, with three screens and an Intel Arc GPU (no particular hardware required).

## Privacy

The black box stores process names and system numbers only: never document
contents, URLs, window titles or passwords. AI analysis is opt-in and uses your
own authenticated CLI (`vibe`, `claude`, `gemini`, `ollama`); nothing is sent
otherwise.

License: GPL-3.0. Issues and pull requests welcome.
