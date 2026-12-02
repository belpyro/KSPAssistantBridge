# KSP Assistant Bridge 0.1.2

A read-only data bridge for KSP 1.12.x / RSS / RO / RP-1 and an MCP server for an
assistant. The game and MCP server can run on separate computers. No OpenAI API
key is required.

## Installation on the Windows gaming PC

1. Close KSP. Extract `KSPAssistantBridge-0.1.2.zip` into a separate folder.
2. Run `Install.cmd`, accept the Windows prompt and select the directory
   containing `KSP_x64.exe`.
3. The installer copies only this mod's two DLLs, preserves or creates the token,
   reserves the HTTP URL for the current user and adds a Windows Firewall rule:
   port 18712, the KSP process, local subnet access only.
4. Start KSP and load a career. The **KSP Bridge** button at the bottom right
   shows server status and collector timing.
5. A connection file is created at `Ships/Script/ksp-bridge-connection.json`.
   Copy it to the Mac and run
   `python3 scripts/configure_client.py /path/to/ksp-bridge-connection.json`.
   If the shared folder is mounted at `/Volumes/script`, import the file directly
   from there. Import saves `settings.local.json` with permissions 0600 and does
   not print the token.

The installer does not change other mods, saves or craft. Passwords/tokens are
not written to the game log. The connection file contains the token; do not
publish it. Administrator rights are required only for the URL reservation and
firewall rule; the game itself runs without elevation.

To specify a different directory or DNS name:

```powershell
.\install-windows.ps1 -KspRoot 'D:\Games\KSP' -ConnectionHost 'dev-win.local'
```

By default, the installer enables `listenAddress = lan` and exports a URL using
the PC's hostname (`<name>.local`). The bridge is not tied to one IP address; the
Mac resolves the current address by name. For a network using another DNS suffix,
set `-ConnectionHost` to a name resolvable on the Mac. When upgrading from a
fixed-IP version, the installer replaces the address in the firewall rule.
Import the new URL into the client once after updating.

For manual LAN setup, reserve `http://*:18712/api/v1/` for the KSP user and
restrict port 18712 to the local subnet in Windows Firewall. LAN access requires
`allowRemote = True`. Without configuration, the mod listens on loopback only.
Passing a specific IP through the installer's `-ListenAddress` option retains
fixed-address mode.

## MCP on the Mac

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e './mcp_server[test]'
.venv/bin/python -m ksp_assistant.server --config /ABSOLUTE/PATH/KSPAssistantBridge/settings.local.json
```

The last command starts a stdio MCP server, not an interactive console. The MCP
client launches it automatically. If the game is not installed yet or no token
has been created, MCP still starts and `get_connection_status` explains what is
missing. JSON configuration is reread on requests, so the token can be updated
without restarting MCP.

Codex configuration:

```toml
[mcp_servers.ksp-assistant]
command = "/ABSOLUTE/PATH/KSPAssistantBridge/.venv/bin/python"
args = ["-m", "ksp_assistant.server", "--config", "/ABSOLUTE/PATH/KSPAssistantBridge/settings.local.json"]
[mcp_servers.ksp-assistant.env]
PYTHONPATH = "/ABSOLUTE/PATH/KSPAssistantBridge/mcp_server/src"
```

Check `get_connection_status`, then `get_capabilities` and `get_career_snapshot`.
In the VAB, use `get_editor_craft`, `get_part_details` and `analyze_craft`; in
flight, use `get_vessel_telemetry` and `get_flight_events`.

## Implemented features

- Career: funds, science, reputation, confidence and unlock credit when the RP-1
  API provides them.
- Technology tree: parents, costs and actual R&D state; the RP-1 queue is separate.
- Part catalog, RealFuels configurations, fuels, Isp curves, TestFlight ratings
  from configuration files and tank modules.
- Active/offered contracts: parameter tree, current completion state and known
  numerical criteria.
- RP-1: launch complexes (mass range, dimensions, GSE and personnel), programs
  and tooling.
- VAB/SPH: actual craft, parent relationships, tags, resources, modules, engines
  and staging events.
- Flight: orbit, total/horizontal/vertical speed, static and dynamic pressure,
  and thrust. Engine state transitions and staging are recorded on physics ticks.
- SQLite telemetry recording through an explicit `start_flight_recording` call;
  there is no background network polling when recording is inactive.
- Launch TWR calculations, launch-complex mass checks and comparisons of
  explicitly specified stage variants using the Tsiolkovsky equation.

All game operations are read-only. There are no commands to launch, stage,
purchase, research or modify a craft. In the catalog, `available` means known
technology availability; check `purchased` and warnings separately for payment
and additional restrictions.

## Performance

- HTTP serves prepared JSON bytes outside the Unity thread. Game objects are
  never passed to the network thread.
- Serialization runs on a separate thread. The queue coalesces updates, keeping
  at most one pending snapshot per document.
- Collectors are split into part/configuration/technology jobs. The shared soft
  budget is 2 ms/frame; an individual API call may exceed it, so
  `max_job_step_ms` is exposed.
- Editor updates are event-driven with a 300 ms debounce. A snapshot is discarded
  if the craft changes during collection.
- Catalogs are cached, invalidated on purchase/research and additionally refreshed
  once per minute outside flight.
- Telemetry updates at 5 Hz; slow data updates every 5 seconds. Engine-transition
  checks use a short loop over cached engines without per-tick string allocations.
- HTTP supports 4 concurrent requests, rate limiting, ETag/304 and catalog pages
  of up to 100 records. Event history is limited to 1,000 entries.
- Each scene/game/active vessel has an epoch. Stale results are not published
  after switching.

Use `get_bridge_performance` to inspect `max_update_ms`, `max_job_step_ms`, the job
queue and errors. These values are measured in your actual game; no claim of
negligible FPS impact is made without those measurements.

## Semantics and limitations in 0.1

- SI units are used. Resource quantities remain in game units; density is kg/unit.
  `surface_speed_m_s` includes the vertical component; horizontal speed is a
  separate field.
- `null` and a warning indicate an unknown/unavailable value, not zero.
- RP-1/RealFuels adapters use cached reflection for specific known fields. Other
  versions may have incomplete coverage, visible through capabilities, warnings
  and error events.
- Unknown Contract Configurator expressions are not reevaluated. Type, text,
  state and supported criteria are returned. The mod does not generate new
  contracts to inspect them.
- Procedural tank cost and mass depend on configuration: the base catalog does
  not replace measurements in the editor.
- Full aerodynamic optimization, automatic craft generation and reliable
  calculations for arbitrary multi-engine crossfeed layouts are outside 0.1.
  `inverseStage` describes events, not a ready-made allocation of fuel to flight
  stages. Approximate delta-v is not presented as exact.
- Catalog sea-level thrust is calculated from the Isp curve; actual in-flight
  thrust is reported separately.
- Catalogs are collected incrementally. `not_ready` immediately after loading is
  normal; readiness is visible in health/performance.

## Source layout

Open `KSPAssistantBridge.sln` in Rider. `src/KspPlugin` contains the game plugin
(`BridgeAddon.cs`, collectors and adapters); `src/KSPAssistantBridge.Core`
contains the independent HTTP/cache/JSON layer. `mcp_server/src/ksp_assistant`
contains the MCP server and analysis. Tests are in `tests` and `mcp_server/tests`.
Build, installation and diagnostic tools are in `scripts`.

`settings.local.json`, SQLite history, `.venv` and `dist` are excluded from Git.
The token is stored only in private local configuration and the installed mod.
The source is prepared for the standalone `belpyro/KSPAssistantBridge` repository.

The optional `exportSnapshots = True` setting writes atomic JSON snapshots to
`PluginData/snapshots` on a background thread; it is disabled for normal HTTP
connections. This is a file-based diagnostic fallback, not extra game polling.

## Building and tests

```sh
python3 scripts/build.py --ksp-root '/path/to/Kerbal Space Program'
python3 scripts/test.py
python3 scripts/package.py
```

Requirements: Mono/mcs, Python 3.12+ and your own KSP DLLs in `*_Data/Managed` or
`KSP.app/Contents/Resources/Data/Managed`. Releases contain only this project's
DLLs; game DLLs are not distributed. SDK-style `net48` projects are also supplied
for IDE/build use with `KspManaged`.

Tests run the real C# HTTP server, check JSON, authorization, pagination, caching
and epoch changes, then connect a real MCP client over stdio. Game adapters are
compiled against KSP, but final RP-1 integration must be checked in the game.

Official Codex MCP configuration documentation: https://developers.openai.com/codex/mcp

## Release packages and CKAN metadata

`release.json` defines version 0.1.2, KSP 1.12.5 compatibility, dependencies
and the exact list of packaged files. A successful build automatically runs
`scripts/package.py`. Its outputs are:

- `dist/KSPAssistantBridge-0.1.2.zip`
- `dist/KSPAssistantBridge-0.1.2.zip.sha256`
- `dist/KSPAssistantBridge-0.1.2.ckan`
- `dist/KSPAssistantBridge.version`

CKAN installs only `GameData/KSPAssistantBridge` from the ZIP. It contains this mod's DLLs,
resources, version file, README and MIT license. Game and third-party mod
libraries, working settings, saves and backups are excluded.
`NetKAN/KSPAssistantBridge.netkan` is prepared for GitHub Releases; its presence alone
does not add the mod to the public CKAN catalog. Metadata URLs use the
`v0.1.2` release tag and are available once that release is published.

After changing `release.json`, synchronize source metadata before building:

```sh
python3 scripts/package.py --sync-metadata
```

CKAN installs the game plugin. Install the Python MCP server separately from
this repository's source using the instructions above. `Install.cmd` and
`install-windows.ps1` are at the ZIP root for optional manual Windows/LAN setup;
CKAN does not run them or change network rules.

## CI/CD

`.github/workflows/ci.yml` runs on pushes, pull requests and manual workflow
runs. It uses GitHub-hosted Ubuntu 24.04, Python 3.12 and Mono/.NET Framework
4.8 references. Official Actions are pinned to verified commit SHAs. Public KSP
API archives, mod dependencies and CKAN schemas are pinned by SHA-256 in `ci.json`.
No private game DLLs or personal access token are required for the build.

To run the same pipeline locally, install Mono (`mcs`, `mono`, `monodis`) and run:

```sh
python3 -m pip install -r requirements-ci.txt
python3 -m pip install -c mcp_server/requirements.lock -e './mcp_server[test]'
python3 scripts/ci.py check
```

The pipeline recreates `dist/`, runs checks that do not require a live game,
validates metadata and ZIP contents, and writes `dist/ci-report.json`. The report
separately lists integration checks that require real KSP/Unity. The Actions
artifact contains the ZIP, SHA-256 file, `.ckan`, `.version` and report.

To release, update `release.json` and assembly versions, synchronize metadata
with `python3 scripts/package.py --sync-metadata`, commit the changes and push
a matching `vX.Y.Z` tag. The tag must exactly match the manifest version.
Publication requires a successful build triggered by a tag push to this mod's
`belpyro` repository; PRs, forks and manual checks do not publish releases.
A draft is created first, all uploaded file hashes are checked, and only then
is the release made public. Retries may repair a draft but never replace files
in an existing public release.
