# Pluto Launcher GUI prototype

GTK4 via PyGObject (4.24 confirmed here; PySide6 is not installed). **Prototype
only** — a front end over scripts that already exist. It never reimplements
launching, warming, benchmarking, or evidence collection.

## Run (only when the GPU window is lifted and you choose to)

```sh
python3 -m gui.app          # the window
python3 -m gui.app --play   # the window, then the game starts from it
```

`--play` is what the "Pluto Launcher — Play" menu entry runs: a launch passes
through the UI first, and the window comes back when the game ends. The gate is
still checked, so in a no-GPU window it shows the reason instead of starting.

Play/Warm/A-B/Build-evidence are disabled while `.agent-lock` says `NONE` or
`bench/REBOOT-REQUIRED` exists; the Doctor button stays available. Series S is
the default profile; Series X is a per-launch `PLUTO_NVIDIA_RES=1440` override
and is never persisted silently.

## Discord Rich Presence (optional, off by default)

The Play page has **Show in Discord** and an **app ID** field. Off by default.

1. Create an application in the Discord Developer Portal. Rich Presence needs
   its **application ID**; that id is public (it names the application, it is
   not a token or a secret).
2. Paste the ID (17–20 digits) into the field and press Enter.
3. Tick **Show in Discord**.

Discord then shows "Pluto Launcher", with "In the launcher" or "Playing the
game". The client talks only to the local Discord client's Unix socket
(`$XDG_RUNTIME_DIR/discord-ipc-N`, `gui/discord_rpc.py`): no network request,
no account, no token. With Discord closed it retries quietly and shows
nothing. The same setting without the window: `PLUTO_DISCORD_RPC=1` and
`PLUTO_DISCORD_CLIENT_ID=<id>` in the config (`scripts/config.sh`).

## Ray tracing (experimental)

The Play page has a **Ray tracing (experimental)** checkbox; it sends
`PLUTO_RT=1`, the title's own RT light and reflections. `run.sh` refuses it
below a 10 GB NVIDIA card, and it is never part of a scored or comparison
row. Unverified: the structure pages still fail C1, and it is slower; the
default stays off.

## First run

The window opens on the first-run page while no game copy is configured: it
finds copies in Downloads/Desktop/Documents, then the check splits the
doctor's own lines into three steps (your copy, Proton/vkd3d/DLL, this PC)
and shows the `./setup.sh` command when the runtime stack is missing. The
grouping lives in `gui/first_run.py` (`setup_steps`) with the GUI tests; no
check or threshold is repeated there.

## Offline validation (safe during the no-GPU window)

```sh
python3 -m compileall -q gui
python3 -m unittest discover -s gui/tests -v
```

The tests import only pure-Python modules (`commands`, `warm_parser`,
`evidence_reader`, `config_table`); they never import GTK, start a game, call
`nvidia-smi`, or write outside a temporary directory.

## Branding (`gui/branding.py`)

The window wears the repository's own `pluto-launcher.png`, and the palette is
read from that design. The Play page is one sentence whose underlined words are
the choices (picture, upscaler, window), then one action slot: Play, or a Stop
button that names what it stops. Neon pink marks Play and the active tab;
cyan marks focus and links; signal red marks errors. The header says a state word only while playing or when a restart is
needed. A launch that ends with an error is reported on the page with the
launcher's last message. Layout and reasons:
`docs/reviews/2026-12-05-gui-redesign.md`. State is re-read every five seconds,
only while the window is visible, so the launcher never costs CPU beside a
scored run. Display-only: no launch, no build, no measurement.

The sentence opens with the quality choice: Auto (it shows the tier this PC's
card memory picks), Minimum to Ultra, or Custom. The tier's resolution and
upscaler come from `scripts/presets.sh`, never from a table in the GUI; changing
either by hand turns the choice to Custom. The choice is remembered in
`~/.config/pluto-launcher/gui-choices` (keys `QUALITY`, `RES`, `UPSCALER`), not
in the shared config, so a saved tier never reaches a bench arm
(`gui/quality.py`).

## First run, saves, updates and builds

- **First run** (`gui/pages/welcome.py`) is shown while no game copy is
  configured. It looks for the title's `.exe` in the player's Downloads, Desktop
  and Documents (plus a folder they pick), lists what it finds, and runs the
  same check as `./play.sh --doctor` on request (the doctor's own OK/WARN/FAIL
  lines are read; no threshold is repeated), told the candidate's path. Choosing
  a copy only records that path through `scripts/config.sh::save_config`, the
  same call `setup.sh` makes; nothing is copied, moved or uploaded.
- **Saves**: before each GUI launch `scripts/saves.sh backup` copies the title's
  save folder into `$PLUTO_STATE_DIR/saves/<UTC stamp>/`, keeping the last
  `PLUTO_SAVES_KEEP` (default 5). `scripts/saves.sh list|restore` lists and puts
  one back; both refuse while the game runs (`game_pids`). The Play page's
  *More options* shows when the last copy was made.
- **Updates**: the *Check for updates* button runs `git fetch` on this copy's
  default remote and `git rev-list --count HEAD..@{upstream}`, then says how
  many changes are new. Nothing is pulled, merged or installed.
- **Builds** (on the Logs page) lists each runtime built under
  `$PLUTO_CACHE/bases` with its session count and frame-weighted median fps from
  this PC's own `play.log` / `play.prev.log` (the same rule as
  `scripts/report.sh`). It is labelled *your sessions, not a benchmark*; the
  build each session ran is the `run.sh` "Pluto build:" line already in the log.

## Scope / constraints

- Allowlisted commands only, `shell=False`, `cwd = repo root` (`gui/commands.py`).
- `Play now` sends SIGINT to the GUI's own `./play.sh` child only; `play.sh`'s
  `stop_warm` handles SIGTERM/wineserver. Never `SIGKILL` a warm. The button
  says what it stops: *Stop game*, *Stop making shaders*, or *Skip shaders and
  play* during the opt-in preload (G-K item 2).
- Switches: static allowlist, `^[A-Z_][A-Z0-9_]*$`, reject CR/LF and
  secret-like keys before calling `scripts/config.sh::save_config` (G-K item 1).
- Evidence: read-only; checks `bench/` and the run dir recorded in
  `result-*.json` for `vram-pmon.csv`, else shows `not recorded` (G-K item 3).
- No network, no credentials, no game-folder writes, no Whiplash binaries run.
- Design + review: `docs/reviews/2026-11-30-launcher-gui-design.md` and
  `docs/reviews/2026-11-30-g-k-gui-design-review.md`.
