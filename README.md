# Sol's RNG Tracker (Desktop, Log-Based)

Windows desktop tracker for Sol's RNG that reads Roblox logs and tracks merchants, biome/aura presence, and runtime session diagnostics.

## Tracker Preview

![Sol's RNG Tracker](assets/tracker.png)

## What it tracks

- Merchant events from chat/log lines (`Mari`, `Jester`, and fallback `merchant npc` signal).
- Live biome + equipped aura from `BloxstrapRPC` Rich Presence logs.
- Biome transition counts (all listed biomes start at `0`).
- Aura history: change count + accumulated time per aura.
- Session/server telemetry:
  - session state and uptime
  - game ID, server ID, endpoint
  - last disconnect reason
  - performance warning counters (`slow` and `timeout` D3D frame-query warnings)
- Optional anti-AFK using virtual controller input (ViGEmBus + `vgamepad`).

## Requirements

- Windows (Roblox Player logs under `%LOCALAPPDATA%\Roblox\logs`).
- Python 3.10+.
- Optional for anti-AFK:
  - `pip install vgamepad`
  - ViGEmBus driver installed on Windows

## Run

```powershell
python main.py
```

## One-Click Setup (Windows)

Run `setup.bat` to:

- verify Python
- install/update required Python packages
- install optional anti-AFK package (`vgamepad`)
- apply FastFlags automatically
- optionally launch the tracker

## CLI quick check

Scan the newest log once and print merchant/presence/runtime summaries:

```powershell
python main.py --scan
```

## FastFlags setup

Use the app button `Setup FastFlags` (or CLI below) to configure logging flags:

```powershell
python main.py --setup-fastflags
```

Then restart Roblox.

## Readiness check

Use app button `Check Ready` (or CLI below) to validate process + log readiness:

```powershell
python main.py --check-ready
```

## Anti-AFK

In the app controls row:

- Click `Anti-AFK On` to start virtual controller anti-AFK ticks.
- Click `Anti-AFK Off` to stop it.
- Set `AFK sec` to any positive number (decimals allowed), then click `Apply AFK Time`.

The app uses no-focus window-message input on Windows, and also uses ViGEmBus when available.
If `vgamepad` or ViGEmBus is missing, anti-AFK can still run in no-focus mode.

## Optional custom log paths

```powershell
python main.py --log-dirs "%LOCALAPPDATA%\Roblox\logs;%LOCALAPPDATA%\Packages\ROBLOXCorporation.ROBLOX_55nm5eh3cm0pr\LocalState\logs"
```

## Notes

- FastFlags written by setup:
  - `FStringDebugLuaLogLevel = trace`
  - `FStringDebugLuaLogPattern = ExpChat/mountClientApp`
- Targets Bloxstrap/Fishstrap `ClientAppSettings.json` first, then Roblox version fallback.
- Handles log rotation and deduplicates repeat log events.
