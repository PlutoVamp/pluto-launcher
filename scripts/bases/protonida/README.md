# Protonida's patch

`scripts/base.sh protonida` fetches
[deynesdev/Protonida](https://github.com/deynesdev/Protonida) at `9d8572f`,
applies this patch and builds it with cargo-xwin. Protonida is written for
Linux and Wine already, so BrayanOfficiel's Proton patches (01-03 of the
other builds) are not applied: it handles `WSAConnectByList` itself.

| Patch | What it adds | Source |
|---|---|---|
| `01-keys-file` | `PLUTO_KEYS_FILE`: keys read from a file as it grows, as the benchmark harness drives the menus | VIctory-NVIDIA's `gameinput.rs`, as it is at `1010e02` |

Its settings are in `run.sh` (`protonida`): those of its own launcher
(`scripts/protonida-launcher.py`), with the card sizes of its README's command
line. `PLUTO_PROTONIDA_RT=1` turns its ray tracing on.
