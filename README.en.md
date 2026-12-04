<p align="center">
  <img src="share/icons/vigie.svg" width="128" alt="Vigie">
</p>

# Vigie

**Watch over, understand and prevent freezes on a Linux desktop.**
Free and open source software by **[Florian Dérail](https://florianderail.fr)**.
*Vigie is French for “the lookout”.*

🇫🇷 **Français : [README.md](README.md)** ·
📖 **Commands and settings : [docs/COMMANDES.md](docs/COMMANDES.md)** ·
🔧 **Technical details : [docs/TECHNIQUE.en.md](docs/TECHNIQUE.en.md)**

> *“My machine used to freeze after an hour or two — mouse dead, keyboard dead,
> not a single line left behind. I wrote Vigie so that it would leave one.”*

Vigie watches memory, swap, CPU, the Intel GPU, your screens and the applications
that actually weigh on the machine. It warns you **before** the freeze, and when
a freeze does happen it has already written down what was going on.

One clear window, a health score, plain French or English sentences, no
technical knowledge required. Everything stays on your computer.

## What it changes, day to day

- **You are warned in time.** “Available memory below 10 % — Opera uses 6.1 GiB,
  Drift 2.3 GiB.” An alert names the problem, the resource and the culprit,
  before saturation.
- **You know what to do.** Each alert comes with a safe, concrete action, and you
  can stop a stuck application in one click, with confirmation.
- **You finally understand your freezes.** After a hard freeze the black box
  tells the end of the story: when the machine stopped answering, and in what
  state (swap full, memory pressure, slow disk).
- **Your work stays intact.** Vigie never closes a video editor, never deletes a
  file, never touches the kernel or the graphics driver.

## Features

**The dashboard**

- A **health ring** and a score out of 100 (“Good”, “Watch”, “Degraded”,
  “Critical”), with the reason in one sentence.
- Memory and swap, CPU, Intel GPU, the state of your **three screens**, disk
  space, temperatures when the sensors expose them.
- The **heaviest applications**, ranked by memory really used, not by a naive sum
  of processes.
- **Recent alerts**, the **incident history** and **recommended actions**, in the
  same window, with simple graphs to spot a drift.

**Before the freeze**

- Alert thresholds for memory, swap and CPU, adjustable without editing a file:
  **⋮ → Preferences** (`Ctrl + ,`).
- **Memory leak detection**: consumption that climbs steadily and never comes
  back down over several minutes — not a single spike.
- Detection of **stuck processes** (the ones that no longer make progress).
- A **“freeze risk” alert**: several weak signals together (swap full, memory
  pressure, slow disk, almost no memory left) raise one clear warning; a single
  isolated signal stays silent.

**After a hard freeze**

- A **black box** on disk: a short, regular record (memory, swap, pressure, load,
  three biggest programs). It survives the freeze because it never waits.
- `vigie blackbox --report` rebuilds the timeline, spots the gap — the moment
  measurements stop — and compares the minutes before and after.
- **Exportable reports** (HTML or JSON), readable by you or, if you want, by an
  AI assistant.

**Three levels of protection**

- **Alert**: a native notification, logged, with the culprit named.
- **Gentle correction**: only what is harmless — its own temporary files, its own
  memory, diagnostic collection.
- **Recovery**: stopping a stuck application **on your confirmation**, never
  automatically for a video editor.

## What Vigie will never do, even if you ask

- delete a personal file, a project or a video edit;
- close or restart **Drift**: it is reported, never touched;
- kill an application just because it uses memory;
- drop the page cache “to make room”: it frees nothing useful;
- reboot the machine, GNOME, Wayland, the graphics driver or the kernel;
- send anything over the network.

Every action is **logged**, everything is **reversible**, and a **dry-run** mode
shows what Vigie would do without changing anything. One button switches
automatic corrections off immediately.

## Install

Requirements (already present on Zorin OS 18 / Ubuntu 24.04): Python 3.11+, GTK 4
+ libadwaita, PyGObject, `psutil`, a user systemd.

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 python3-psutil
```

Get the code, try it, install it:

```bash
git clone https://github.com/FloDerail/vigie.git && cd vigie
./bin/vigie dashboard      # run without installing anything
./install.sh --dry-run     # show what would change
./install.sh               # install: service, menu entry, `vigie` command
```

The installation stays **inside your home folder**, with no administrator
password. Vigie starts with your session (a `systemd --user` service) and is
removed by `./uninstall.sh`.

Two optional actions are the only ones needing `sudo`, and only when you ask:
enabling **compressed swap** (zram, `scripts/setup-zram.sh`) or dropping swap once.

## Usage

```bash
vigie dashboard                    # the dashboard
vigie status                       # current state of the machine and the service
vigie check                        # compatibility audit, read-only
vigie settings                     # settings (also in Preferences)
vigie blackbox --report            # what happened before a freeze
vigie report --format html --open  # a diagnostic report to share
```

Every command, option and configuration key is described in
**[docs/COMMANDES.md](docs/COMMANDES.md)**.

## Discretion

Vigie is meant to watch, not to be noticed: a few milliseconds of measurement
every few seconds, a handful of megabytes of memory. The pace only speeds up when
a resource approaches a threshold, then goes back to sleep.

## Frequently asked

**Does anything leave my machine?** No. Optional AI analysis uses the assistant
you already installed yourself, and never runs on its own.

**Why did it freeze while Vigie was running?** When the machine locks up, nothing
runs, Vigie included. That is exactly why the black box writes to disk without
waiting: after the reboot it tells the minutes before.

**Does it work with three screens and Wayland?** Yes — that is the setup it is
developed and tested on every day (Zorin OS, GNOME, Wayland, two external screens
plus the laptop one).

**And dictation?** It lives in a separate app,
**[Plume](https://github.com/FloDerail/plume)**: speech becomes text in any
window. Both install and run independently.

## Contributing

Freeze reports are the most useful contribution: run `vigie blackbox --report`
after a freeze and attach the result to an
[issue](https://github.com/FloDerail/vigie/issues). No personal data, no document
content, no full web address is included.

## Author

Vigie is created and maintained by **Florian Dérail** — 🌐
[florianderail.fr](https://florianderail.fr) · GitHub
[@FloDerail](https://github.com/FloDerail).

## License

Free and open source software: © 2026 Florian Dérail, released under
**GPL-3.0-or-later**. See [LICENSE](LICENSE).
