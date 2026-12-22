<div align="center">

# NHL 24 Roster Editor

**A local, browser-based editor for NHL 24 custom-roster saves.**
Edit players, X-Factors and lines, sync real-world rosters, run the offseason, and undo anything, with a backup before every save.

![Windows](https://img.shields.io/badge/platform-Windows-0078d4)
![Python](https://img.shields.io/badge/python-3.10%2B-3776ab)
[![CI](https://github.com/hilals/nhl24-roster-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/hilals/nhl24-roster-tool/actions/workflows/ci.yml)
![No cloud](https://img.shields.io/badge/runs-100%25%20on%20your%20PC-2ea44f)
[![Support on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20the%20project-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/hishak)

<img src="docs/images/players-editor.png" alt="The Players tab: a searchable list on the left, the player editor on the right" width="900">

<sub>Screenshots show sample data: every player name in them has been replaced.</sub>

</div>

---

## What it is

A tool for NHL 24 on PC (including the shadPS4 setup). It opens your custom-roster saves, lets you change almost everything on a player card, keeps lines and rosters legal, and writes the save back safely. It runs on your own machine as a small local web page; nothing is uploaded.

## Features

### Players
- **Search and filter** the whole game: by team, league, position, age, overall, handedness, X-Factor, or free agents only.
- **Edit the card:** overall, role, potential, gold and silver X-Factors, and every attribute. Overall follows your attribute edits using a fitted formula, with a warning when the numbers stop making sense.
- **Hover any X-Factor** to read what it does.
- **Create players**, **trade** or **move** them between any team of any league, **release** them to free agency, and set **portraits** (drag, zoom, optional background removal).
- **Compare** 2 to 4 players or teams side by side.
- **Bulk edit** a ticked selection: set or adjust an attribute, set the gold ability, handedness, team or reset portraits. One bulk action is one undo step.

### Teams and lines
- Every league the save contains: NHL, AHL, ECHL, CHL and the European leagues. Rosters are checked against each league's standard (18 skaters and 2 goalies dressed).
- **Full line editor:** even strength, power play, penalty kill, 4-on-4, 3-on-3, extra attacker and shootout order. Auto-fix re-deals a flagged team.

<p align="center"><img src="docs/images/team-roster.png" alt="A team page with dressed players and X-Factor chips" width="800"></p>

<p align="center"><img src="docs/images/lines-editor.png" alt="The line editor" width="800"></p>

### Sync with the real world
- **Daily Faceoff:** pull current lines, power play and penalty kill for all 32 teams. Injured players are scratched automatically.
- **AHL rosters:** fetch the live clubs from the official feed and preview every move, release and new player before applying.
- **Real roster check:** compare the game with the current NHL rosters, move players to the right team and create the ones the game is missing.
- Every sync shows a full preview first. Unmatched names can be linked by hand, and syncs never touch an existing player's ratings.

### Offseason wizard
Age everyone, retire veterans, add the draft class from a file, assign draftees to their clubs, fix unsigned players, and refill every team's lines, as six optional steps. Each one has a preview and is one undo step.

<p align="center"><img src="docs/images/offseason-wizard.png" alt="The offseason wizard" width="800"></p>

### Safety first
- **Nothing is written until you press Save.** Every edit sits in a review list you can inspect.
- **Undo, redo and per-change revert**, including changes you made earlier in the session.
- **A backup before every save.** Your Main roster slot asks twice. Backups can be restored, or sent to the Recycle Bin, never permanently deleted.
- **A change journal** is written next to each save, so you can see later what a save changed.

<p align="center"><img src="docs/images/review-changes.png" alt="The review-changes list with undo and revert" width="800"></p>

### Share and bulk tools
- **Export and import** every player as CSV, edit in a spreadsheet, import with a preview.
- **Roster patch:** send your card changes to someone else as a small text file. No portraits, no ratings you did not touch.
- **Portrait library:** replace, remove or re-link pictures, and bulk-import files.
- **Share roster:** a zip with an installer for your roster.

## Install (one-click Windows package)

1. Download the latest **`nhl24-roster-editor-v….zip`** from the [Releases page](https://github.com/hilals/nhl24-roster-tool/releases).
2. Extract it anywhere. The folder contains the tool and the Python it runs on; there is nothing to install.
3. Double-click **`run_gui.bat`**. If the editor does not find your game, type or browse to the game folder (the one that contains `user\home`).
4. Open **http://127.0.0.1:8765** in your browser.

You need at least one Custom Roster saved in NHL 24 first (the game creates it when you save a roster to a Custom Roster slot; the editor says so if it finds none). Use the free test slots (`RosterCustom5` and `RosterCustom6`) until you are comfortable. If the window closes immediately, install the [Visual C++ Redistributable 2015-2022 (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe) and try again. When a new version is out, the editor shows a notice at the top. In the Windows package it has an **Update now** button that downloads the new version, checks it, restarts the editor and keeps your settings (the old version is kept in the `update` folder). The full manual is [GUI_README.md](GUI_README.md).

## Install (Linux AppImage)

1. Download the latest **`NHL24-Roster-Editor-v…-x86_64.AppImage`** from the [Releases page](https://github.com/hilals/nhl24-roster-tool/releases). It is one file with its own Python inside (x86_64, for example a Steam Deck in desktop mode).
2. Make it executable (`chmod +x NHL24-Roster-Editor-v*.AppImage`, or tick "Allow executing" in the file's properties) and start it.
3. Open **http://127.0.0.1:8765** in your browser and point the editor at your game folder with the folder box.

On first start it copies the app to `~/.local/share/nhl24-roster-editor/app` and runs it from there, so your settings survive a new version. The update notice links to the release; download the new AppImage and start it instead of the old one. If it does not start, your system may lack FUSE: run it with `--appimage-extract-and-run`.

## Mac app (Apple silicon, this fork)

This fork adds a native macOS app around the editor: its own window, Python inside, arm64 only (no Rosetta). It needs macOS 12 or newer on an M-series Mac. The editor itself is the work of [hilals](https://github.com/hilals/nhl24-roster-tool); the original project has no license file, so this fork publishes source only. Ask the author before you share a built app with other people.

- **Build it:** `packaging/build_macos.sh --smoke` on an Apple silicon Mac with the Xcode command line tools. The app lands in `packaging/dist` as a zip.
- **First start:** the app is not notarized. If macOS blocks it, open **System Settings > Privacy & Security** and press **Open Anyway**.
- **Game folder:** press **Browse** and pick your 24mac (PS4Recomp) folder, the one that contains `data`, or a shadPS4 game folder. Quit the game before you save a roster.
- Settings live in `~/Library/Application Support/nhl24-roster-editor/app`, the log in `~/Library/Logs/NHL 24 Roster Editor.log`.

<details>
<summary><b>Run from source (development)</b></summary>

Requires Python 3.10+.

- Start: `run_gui.bat` (installs `lz4` and `xxhash` on first run).
- Linux and macOS: `./run_gui.sh` does the same. If `lz4` and `xxhash` are not installed it puts them in a private `.venv` (Debian/Ubuntu need `python3-venv`). Moving backups to the trash there needs `gio`, `trash-put` (trash-cli) or `kioclient`; without one the editor refuses and leaves the backup alone. Point the editor at your game folder with the folder box on first start (Linux has no folder window unless Python's tkinter is installed).
- Build the Linux AppImage yourself (one file, Python inside): `packaging/build_appimage.sh [--smoke]` on an x86_64 Linux machine or WSL. On first start it copies the app to `~/.local/share/nhl24-roster-editor/app` and runs it from there, so `config.json` and `slot_names.json` survive updates.
- Development dependencies: `pip install -r requirements-dev.txt`.
- Tests: `python -m pytest`. The real-save tests also need `NHL24_TEST_SAVE` pointing at a **test** slot (`RosterCustom5` or `RosterCustom6`), never your Main slot.
- Lint: `ruff check --select F821,E9 tool scripts tests`.

The frontend is plain HTML, CSS and JavaScript with no build step.

</details>

<details>
<summary><b>Releasing</b></summary>

Tag `vYYYY.MM` (or `vYYYY.MM.N` for a second release in the same month; matching `tool/gui/version.py`). GitHub Actions builds the Windows package on a clean Windows runner and the Linux AppImage on an Ubuntu runner, smoke-tests both, and attaches them (each with a `.sha256` checksum) to the release. Running the Release workflow by hand, or a PR that changes `packaging/` or the workflow, builds and smoke-tests both without attaching anything.

</details>

## Status and limits

The editor is under active development, and the test suite covers the save format, lines, syncs and the offseason wizard on synthetic data. Not everything has been confirmed inside the game yet, so **try changes on a spare roster slot first**. Known limits are listed in [GUI_README.md](GUI_README.md#known-limits), and contracts are not decoded yet. The roadmap is in [ROADMAP.md](ROADMAP.md).

## Privacy and data

- Everything runs on your own machine. The network calls are the ones you click (downloading current NHL and AHL rosters, **Check for updates**), plus one small daily check of this repository's releases page, so the editor can tell you when a new version is out. It sends nothing about you or your rosters, and you can switch it off under Tools, Help.
- **No game data lives in this repository**: no saves, ratings tables, portraits or scraped datasets. Local data files you create stay on your PC and are git-ignored. See [DATA_POLICY.md](DATA_POLICY.md).

## Support the project

The editor is free to use. If it saved you time or made your roster better, you can [support its development on Ko-fi](https://ko-fi.com/hishak). Thank you!

## Disclaimer

This is an independent fan project. It is not affiliated with or endorsed by EA, the NHL or the NHLPA. NHL 24 and the other names, logos and game content belong to their owners. You need your own copy of the game, and you edit your own saves at your own risk.
