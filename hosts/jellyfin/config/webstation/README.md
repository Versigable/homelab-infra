# webstation (RomM emulator streaming)

Files `scripts/deploy-webstation.sh` installs (every file in these four folders) under `/home/jf/webstation-hub/` and
`compose/webstation.yml` mounts read-only into all three containers. They fill gaps in
the romm-broker shipped with `lscr.io/linuxserver/webstation:romm-version-v0.15.0`:

| File | Mounted at | Why |
|------|-----------|-----|
| `custom-cont-init.d/40-webrtc-public-ip` | `/custom-cont-init.d` | Runs as root at every start; does nothing unless the instance sets `SELKIES_MODE=webrtc`. Resolves `WEBRTC_PUBLIC_HOST` with `bin/webrtc-public-ip` and writes the address to `SELKIES_WEBRTC_PUBLIC_IP`, which Selkies accepts only as an IP. If the name gives no public IPv4 (missing record, or a proxied record answering with Cloudflare's IPs), the instance falls back to websockets mode. See "WebRTC over UDP" below. |
| `custom-cont-init.d/45-broker-full-save-export` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Patches one line of the romm-broker (`api.py`, in the container layer) so that on Xbox, Wii, 3DS, PSP and PS Vita the exit dump ships the game's **whole** save tree. Otherwise it ships only the files the session wrote, while RomM restores only the newest archive. So a session that left a file alone made the next launch lose it (Shenmue II lost save slot 1, 2026-11-07). That's safe because those emulators wipe the game's save tree before each restore (`clears_stale_saves`). GameCube and PS2 don't need it: RomM's whole-card sync covers them (`memory_card_sync` per platform in RomM's `config.yml`). Idempotent; a container restarted with an older patch from it gets the platform list rewritten; if a new image changes the line, it logs and leaves the broker alone. |
| `custom-cont-init.d/46-xemu-fresh-hdd` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Builds `/config/xemu/xbox_hdd.pristine.raw` once from the blank seed image (8 GiB sparse, ~320 KB allocated) and patches the broker's `Xemu.launch()` so that every Xbox session starts from a sparse copy of it (instant). Without it, the broker cleared and rewrote the title's saves on the shared HDD image with libfatx, which failed mid-way on files the game itself wrote ("could not inject …", "N of M restored save file(s) did not reach …") and left 0-byte files that the next exit archived (Shenmue II, 2026-11-07). Injection into a fresh image wrote all 15 files of a Shenmue-shaped set, 0-byte and 7 MB included. Also isolation: nothing from earlier sessions or other titles stays on the image. Idempotent; if the seed or the broker's line is not as expected, it logs and the broker keeps its own behaviour. |
| `custom-cont-init.d/47-selkies-webrtc-coop-slot` | `/custom-cont-init.d` | Runs as root at every start, before Selkies. Patches Selkies' WebRTC signaling server (2.0.0; the anchor still matches 2.2.1 in romm-v0.15.3-ls52, which logs "patched") (`webrtc_signaling_server.py`, in the container layer) so a co-op player joining no longer kicks the host off. In WebRTC mode the page claims player slot 1 when its URL has no `#playerN` (RomM's join link has none), and the server keeps one peer per slot, so the joiner evicted the host (black screen), the host's reload evicted the joiner, and so on ("Evicting peer ... holding slot 1 for reconnect", Forge and jf 1, 2026-11-26). Under the broker's session token it now ignores the page's claim: the engine already takes each player's gamepad slot from the token, which the host assigns in RomM's room panel. A reload still replaces its own old connection (controllers by Selkies' rule, viewers by the same token). Tested offline against the real class: the original reproduces the kick, the patch keeps host and joiners through joins, reloads and pad hand-offs. Idempotent; if a new image changes the code, it logs and leaves Selkies alone. |
| `custom-cont-init.d/48-n64-core-check` | `/custom-cont-init.d` | Runs as root at every start; only logs. Reports whether the installed N64 core is the homelab build (`hosts/jellyfin/n64-core/`: libretro's mupen64plus-next plus five upstream GLideN64 fixes, among them Mario Kart 64's split-screen item box, minimap and lap/time HUD). The broker downloads libretro's nightly only when no core is installed and never replaces one, so a fresh `/config` would quietly get the unpatched core at its first N64 launch; this logs a WARNING then. Remove it with `hosts/jellyfin/n64-core/` once libretro carries the fixes. |
| `custom-cont-init.d/49-retroarch-upscale` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Adds four core options to the romm-broker's platform table (`retroarch_platforms.json`, in the container layer): Dreamcast and N64 render at 1440x1080, PS1 at 4x, and Dreamcast keeps each game's memory cards (`reicast_per_content_vmus = All VMUs`; the broker's own table names it `flycast_per_content_vmus`, which this core ignores, so every game shared one set of cards per station in `system/dc/`, outside the save archive, and in-game saves never reached RomM). Now they are `saves/Flycast/<product code>.A1.bin` ... `D1.bin` (e.g. `MK-51049.A1.bin`), which the per-game save archive carries. The broker rewrites its core options file at every launch with only what that table pins, so the table is the one place a core option survives. A platform is skipped, with a log line, if the table maps it to another core. See "Internal resolution" below. |
| `custom-cont-init.d/51-wiiu-gamepad-window` | `/custom-cont-init.d` | Runs as root at every start, after the image has written labwc's `rc.xml` and before labwc and the broker start. Gives Wii U games their second screen, laid out like the 3DS: sets `<open_pad>true</open_pad>` in Cemu's `settings.xml`, and adds a labwc window rule that puts Cemu's "GamePad View" window at the middle right of the stream (480x270 at 1440,405), on top of the fullscreen TV picture, with no title bar and without taking focus. Players tap the GamePad screen with the mouse. The image regenerates `rc.xml` at every start, so the rule is added again each time. See "Wii U GamePad screen" below. |
| `custom-cont-init.d/52-eden-nvidia-vulkan` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Installs `/usr/local/games/eden` (container layer), a wrapper that sets `VK_DRIVER_FILES` to the NVIDIA Vulkan ICD and runs the image's `/usr/bin/eden`; it comes first on the broker's PATH. Eden's bundled loader (sharun AppImage, since ls52) never looks in `/etc/vulkan/icd.d`, where the NVIDIA toolkit puts that file, so even with compose's `SHARUN_ALLOW_SYS_VKICD=1` it fell back to llvmpipe: CPU rendering, Tears of the Kingdom stuck loading at 100% CPU. Check Eden's log (`/config/.local/share/eden/log/eden_log.txt`) for `GPU vendor 8 (Nvidia)`; `(llvmpipe)` means it's back on the CPU. Where a station has Eden's official **gcc-standard** build of the image's Eden version extracted at `/config/eden-v0.2.1-gcc`, the wrapper runs that instead of the image's clang-PGO build: Tears of the Kingdom froze after 9 minutes on clang-PGO and ran 55 minutes on GCC (the Forge, 2026-11-30). It's ignored, with a log line, once the image's Eden version differs; then delete it. Staged by hand (the Forge since 2026-11-30): download `Eden-Linux-<version>-amd64-gcc-standard.AppImage` from the release, check its SHA-1 against the release's `.zsync` header, `--appimage-extract` as abc, remove `shared/lib/libudev.so*` (as the image does), move `AppDir` there. |
| `custom-cont-init.d/53-arcade-platforms` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Adds `mame` (libretro MAME, 0.289), `naomi` and `atomiswave` (Flycast) to the romm-broker's platform table, in the container layer. RomM's `config.yml` binds the library folders `mame/`, `naomi/` and `atomiswave/` to these slugs (`system.platforms`); without that, RomM's aliases fold them into `arcade`, the browser player's FinalBurn Neo library. Every game zip is self-contained (parent, BIOS and device ROMs merged in; all three emulators find ROMs by CRC); a game with a CHD is a folder, `<set>/<set>.zip` beside `<set>/<set>/<disk>.chd`. Flycast still loads the Naomi/Atomiswave BIOS only from `<system>/dc/<bios>.zip` (it opens the game zip for its BIOS by bare file name, which never resolves), so `naomi`, `naomi2`, `awbios`, `hod2bios`, `airlbios` and `segasp` are linked there from the library's `extras/flycast/`. Pins MAME's light-gun mode on (the mouse aims) and Naomi/Atomiswave at 1440x1080. Links `<system>/mame/samples` to the library's `extras/mame/samples`. `model3` (Supermodel) is in the image's table already. An entry the image already has is left as it is. |
| `custom-cont-init.d/54-vita3k` | `/custom-cont-init.d` | Runs as root at every start, before the broker. Adds a PS Vita launcher to the romm-broker, in the container layer: copies `seed/broker-vita3k.py` into `webstation_broker/emulators/` and registers it as `vita3k` in the broker's `REGISTRY`. The image has no Vita emulator, so Vita3K itself is staged by hand per station (see "PS Vita" below); this script only logs whether it and Sony's firmware are there. RomM routes `psvita: vita3k` (jf 1-3). Idempotent; a changed launcher is replaced; if the registry lines aren't where expected (a new image), nothing is registered and it says so; a file that doesn't compile is put back. |
| `custom-cont-init.d/50-seed-emulators` | `/custom-cont-init.d` | Runs as root at every start. Copies the PS1, PS2 and Dreamcast BIOS from the RomM library into DuckStation, PCSX2, Flycast and RetroArch, and pins PCSX2 to the USA SCPH-39001 BIOS. Installs PCSX2's `patches.zip` (upstream's rolling release, validated, refreshed weekly). Sets up xemu: `xemu.toml` with the library's MCPX and Complex 4627 images, a blank HDD, and port 1 on the virtual pad. Installs the full PPSSPP and Wii control maps and the Wii-only Dolphin game settings, binds PCSX2's port 2 (player 2) to the second browser pad, and sets PPSSPP's memory stick to 1 GB. Copies RetroArch's controller profiles and menu assets from the image (`/usr/share/libretro`) when `/config` has none; without the profiles RetroArch ignores Selkies' virtual pads ("Microsoft X-Box 360 pad (0/0) not configured"). Installs the N64 and Mario Kart 64 Xbox-pad remaps and the Naomi/Atomiswave light-gun remaps, and turns off RetroArch's `remap_save_on_exit`. Adds the performance defaults below to Dolphin's `GFX.ini`, `PCSX2.ini` and `xemu.toml`. Copy-if-missing or set-if-missing only, except the three Selkies page scripts (gamepad shim, video sink, playout buffer), which it installs into the Selkies web root (`/usr/share/selkies/web`, container layer) and loads from `index.html` on every start. |
| `custom-services.d/svc-ppsspp-shm-reaper` | `/custom-services.d` | s6 service. Deletes `/dev/shm/PPSSPP_ID` whenever PPSSPP isn't running; otherwise every launch after a broker stop is a "secondary instance" with game volume 0. |
| `custom-services.d/svc-webrtc-ip-watch` | `/custom-services.d` | s6 service; sleeps on instances without `WEBRTC_PUBLIC_HOST`. Every 5 minutes it re-resolves the public address. When the WAN IP changes (DDNS), it writes the new one and restarts Selkies at once, since sessions on the old address are already broken. When the instance fell back to websockets at start and the name resolves again, it restarts Selkies into WebRTC, but only while nobody is connected. |
| `seed/ppsspp-controls.ini` | `/seed` | PPSSPP 1.20.4's default Linux map (QWERTY keyboard + pad 0) plus the broker's `[`/`]` save/load keys, generated from the v1.20.4 sources. The broker's own seed holds only those two keys, and PPSSPP unbinds everything a `[ControlMapping]` section leaves out. |
| `seed/dolphin-WiimoteNew.ini` | `/seed` | Wiimotes 1-4 as emulated Wiimotes with a Classic Controller, bound to SDL pads 0-3 using the names the broker's own GameCube template uses (`SDL/<n>/Xbox 360 Controller`). The broker configures only GameCube pads, leaving Wii games on Dolphin's keyboard/mouse default. |
| `seed/dolphin-wii-GameSettings.ini` | `/seed` | Installed as `R.ini` and `S.ini` in Dolphin's `GameSettings` (missing files only). Dolphin applies a one-letter game INI to every game ID starting with that letter, which covers all Wii discs; GameCube discs (G...) are untouched. It turns the GameCube ports off in Wii games, so a Wii game that also takes a GameCube controller (Brawl, Mario Kart Wii) doesn't see one browser pad as both a GameCube controller and a Classic Controller. It also connects Wii Remotes 2-4, which Dolphin leaves off by default, so co-op players' pads work in Wii games. |
| `seed/retroarch-n64.rmp` | `/seed` | Installed as RetroArch's N64 core remap, `config/remaps/Mupen64Plus-Next/Mupen64Plus-Next.rmp` (missing file only), for players 1-4. mupen64plus_next makes R2 a "C-button mode" key: while RT is held, N64 A and B stop working and the face buttons turn into C buttons, so an Xbox player who squeezes RT loses the gas in Mario Kart 64. It sends RT to N64 R (like RB) and Xbox B to N64 B (alongside X, which is B by position). Everything else is the core's default: A = A, X = B, LT = Z, LB = L, RB = R, right stick = C buttons. |
| `seed/retroarch-n64-mario-kart-64.rmp` | `/seed` | Installed under each Mario Kart 64 dump's name in the same folder (USA, USA LodgeNet, Europe, Europe Rev 1, Japan, Japan Rev 1; missing files only). RetroArch loads only the most specific remap (game, then content dir, then core) and never merges them, so it repeats `retroarch-n64.rmp` and adds LB = Z (item, like LT) and Back = L (music volume). The result: A gas, B or X brake, LT or LB item, RT or RB hop/drift, right stick camera and screen displays. The broker forces `game_specific_options` off and rewrites the core options on every launch, so remap files are the only per-game controls that persist. `remap_save_on_exit` is off (set in `retroarch.cfg`) so a player's in-game remap can't overwrite them; saving from Manage Remap Files still does. |
| `seed/retroarch-flycast-lightgun.rmp` | `/seed` | Installed under each Naomi/Atomiswave light-gun game's set name in `config/remaps/Flycast/` (missing files only): Confidential Mission, Death Crimson OX, The House of the Dead 2, Lupin the Third: The Shooting, Manic Panic Ghosts, Mazan, The Maze of the Kings, Ninja Assault, Sega Clay Challenge, Ranger Mission, Sports Shooting USA, Extreme Hunting 1 and 2 (the library's games that Flycast itself sets up as light-gun or touch-screen games). It makes port 1 Flycast's "Light Gun" device; the broker leaves every port a pad, and with a pad Flycast aims with the left stick, so the mouse did nothing. RetroArch's Wayland input reads the gun from the mouse alone, whatever is bound: left button = trigger, right = Start, left and right together = Coin, a shot outside the game's picture = reload. Player 2 stays a pad. Tested 2026-12-04 through RomM on jf 1: House of the Dead 2 (coins, start, fire, reload), Confidential Mission (start, calibration, briefing) and Sports Shooting USA (coins, start, fire; the crosshair follows the mouse). |
| `seed/selkies-gamepad-shim.js` | `/seed` | Loaded by the Selkies page ahead of its own bundle. Rewrites controllers Chrome reports without a standard layout into the standard one, from per-controller profiles keyed by OS, browser and USB vendor/product ID. Without it, the Selkies client turns raw axes 4/5 into the d-pad and ignores hats, so a PowerA GameCube-style pad (`20d6:a711`) has its C-stick driving the d-pad and no working d-pad, and its stock jsdb profile crosses A and B in Dolphin. Profiled: PowerA GameCube-style wired, Chrome on Windows. To add a pad, read `navigator.getGamepads()` on that machine while pressing each control. |
| `seed/selkies-video-sink.js` | `/seed` | Loaded by the Selkies page ahead of its own bundle. Hides `MediaStreamTrackGenerator`, so Chromium browsers (Chrome, Brave, Edge) decode and draw full-frame video in the Selkies video worker on an OffscreenCanvas, the path Firefox takes. Otherwise they decode on the page's main thread, where a backed-up decoder drops frames until a key frame arrives, and feed a `<video>` element. On that path, streams froze for about a second at a time while the bytes kept arriving. Firefox froze much less (2026-10-12). The client's `[Selkies] video sink: …` console line shows the path in use. If the worker fails, Chromium now falls back to the page's 2D canvas, not to the `<video>`. To compare in one browser, run `localStorage.setItem("homelab.videoSink", "mstg")` in the stream frame's console and reload (`localStorage.removeItem("homelab.videoSink")` to undo). |
| `seed/selkies-playout-buffer.js` | `/seed` | Loaded by the Selkies page ahead of its own bundle. Patches the client's video worker (by wrapping `Blob` when the client builds it from source) so decoded frames go through a small playout buffer: each gets a due time one measured frame period after the last, held about 50 ms behind its arrival, and frames are drawn on the display's refresh. Without it the worker draws each frame the moment it's decoded, so frames that arrive bunched (WebSocket over Cloudflare's tunnel, a TLS-scanning antivirus) show as hitches although the server sends a steady 60 fps. A late frame is shown at once; after a burst the clock drops back to the target rather than letting latency pile up. Costs about 50 ms (the default since 2026-10-25: 25 ms was enough on a wired link, not for a co-op friend on weak Wi-Fi). Tune or turn off per browser with `localStorage.setItem("homelab.playoutMs", "33")` or `"0"` in the stream frame's console, then reload. Checked offline against a 10-12-like arrival profile: one-frame hitches 38 -> 1 per 20 s at 25 ms; on a harsh Wi-Fi-like profile 49 -> 31 at 25 ms and 49 -> 1 at 50 ms. |
| `seed/selkies-webrtc-volume.js` | `/seed` | Loaded by the Selkies page ahead of its own bundle. RomM's stream page sets the volume by posting `setVolume` (0..1) and `setMute` into the frame, and Selkies 2.0.0 applies both only to its websockets GainNode. In WebRTC mode the audio plays through the stream's `<video>` element, so the slider did nothing (2026-11-07). This applies the same messages to every media element whose stream carries audio. Mute is volume 0, never `.muted` (unmuting by script can make Chromium pause autoplayed video), and it re-applies every 500 ms for streams that connect later. In websockets mode it does nothing. |
| `seed/webrtc-rtc.json` | `/seed` | The RTC config (`SELKIES_RTC_CONFIG_JSON`) for instances in WebRTC mode: no STUN or TURN servers. It outranks Selkies' other STUN/TURN sources, the last of which is a public third-party relay (`staticauth.openrelay.metered.ca`, with a published shared secret). Selkies trusts the file only if root owns it and it isn't group- or world-writable, as deploy installs it. |
| `seed/xemu-xbox_hdd.qcow2.zip` | `/seed` | xemu's official blank 8 GiB HDD (xemu-project/xemu-hdd-image 1.0, sha256 `d9f5a4c1…bb39`). It's extracted to `/config/xemu/xbox_hdd.qcow2` once, and the broker converts it to raw on first launch. |
| `seed/broker-vita3k.py` | `/seed` | The PS Vita launcher `54-vita3k` installs. It boots an installed, decrypted Vita app straight from the read-only library (`roms/psvita/<Game>/`, holding `eboot.bin` and `sce_sys/`): it reads the title id from `sce_sys/param.sfo`, links `ux0/app/<TITLEID>` in Vita3K's data root to the folder, pins a few `config.yml` keys (2x render, fullscreen, no Discord presence, Vulkan validation layer off) installs the game's licence when the folder has one (`sce_sys/package/work.bin` → `ux0/license/<TITLEID>/<CONTENT_ID>.rif`; NoNpDrm games keep an encrypted `eboot.bin` that Vita3K decrypts with it at load) and runs `Vita3K --frontend sdl -F -r <TITLEID>` with `VK_DRIVER_FILES` set to the NVIDIA ICD (the AppImage bundles its own Vulkan loader) and `SHARUN_ALLOW_LD_PRELOAD=1` (the AppImage's launcher otherwise drops Selkies' input interposer, and Vita3K sees no controller). Saves are `ux0/user/00/savedata`, cleared before every restore; no save states. |
| `bin/azahar-xcb` | `/opt/webstation-bin` | The `AZAHAR_BIN` launch wrapper. It forces `QT_QPA_PLATFORM=xcb` because on native Wayland Azahar's frames never reach the window on NVIDIA (the game runs with audio, but the screen stays black). |
| `bin/webrtc-public-ip` | `/opt/webstation-bin` | `webrtc-public-ip <host>` prints the public IPv4 a WebRTC instance should advertise, or exits 1 with a reason when the name doesn't resolve, isn't public, or answers with a Cloudflare proxy address. Used by `40-webrtc-public-ip` and `svc-webrtc-ip-watch`. |
| `host/webstation-azahar-cache-sync` + `.cron` | not mounted: `/usr/local/sbin/`, `/etc/cron.d/` on jf | Hourly root cron job (journal tag `webstation-azahar-cache-sync`). Copies each 3DS game's Azahar OpenGL shader cache from the instance with the largest one to the others, never into an instance running Azahar. OpenGL Azahar compiles shaders on first use (hitches in new areas) and precompiles its whole cache at game start, so a shader any instance built stops hitching on all three. Vulkan, the only renderer with background compiling, stalls at ~4 FPS here. |

Each container's `/config` (cores, BIOS copies, emulator settings, broker exports) lives
in `/home/jf/webstation-hub/config`, `config-2` or `config-3` and is not in git.

## Three instances

One webstation runs one game session, so there are three, to let three games stream at once.

| Instance | Container | `/config` | jf vCPUs | Broker (RomM, LAN) | Player path (Traefik) |
|---|---|---|---|---|---|
| 1 | `romm-webstation` | `config` | 0-7 | `http://10.0.1.8:3010` | `/streaming` |
| 2 | `romm-webstation-2` | `config-2` | 4-11 | `http://10.0.1.8:3020` | `/streaming-2` |
| 3 | `romm-webstation-3` | `config-3` | 8-15 | `http://10.0.1.8:3030` | `/streaming-3` |

Each runs on 8 of jf's 16 vCPUs, overlapping so no vCPU serves more than two stations (a
cpuset, not a CFS quota), and is capped at 10 GiB since 2026-12-02 so each can take the big
Switch games (3 GiB until 2026-11-28, then 5 GiB for Wii U/Cemu, then 8 GiB with station 3 at
10 GiB; jf has 32 GiB, so the three caps overcommit it on purpose). All three share the
3060 Ti. `oom_score_adj: 500` makes a game, not Jellyfin, the kernel's first pick if jf as a
whole runs out of memory. The cpusets keep an emulator's hot thread from being bounced across
every vCPU, which cost xemu about 8% of its CPU time. jf is VM 108 on rogue (16 host threads,
no host affinity) since 2026-10-24; its RAM and vCPU count live in the Proxmox config, not here.
They share `BROKER_SECRET`: RomM's `STREAMING_BROKER_SECRET` env var overrides every
container's `broker_secret`, so the secrets can't differ.

RomM pools containers that run the same emulator and core for a platform (`interchangeable_with`
in RomM 5.4.0), and a launch takes the first free one in config order, so instance 1 stays warm.
When all three are busy, players see "All 3 containers for this platform are in use".
The pool is RomM's `streaming.containers` list in its live `config.yml` on ServiceHub (not in git):
three entries with identical `platforms`, differing only in `label`, `host`, `subfolder` and `broker_host`:

```yaml
- label: jf webstation 2
  protocol: webstation
  host: /streaming-2
  subfolder: /streaming-2
  broker_host: http://10.0.1.8:3020
  platforms: { ... same as instance 1 ... }
```

Same-origin pool members each need their own proxied path, which is why every instance has
its own `SUBFOLDER` and Traefik routers rather than one load-balanced path.

Changing any of these files restarts all three containers on deploy, ending any running sessions.

## WebRTC over UDP (all four, since 2026-11-07)

By default Selkies sends video, audio and input in one WebSocket, which is TCP from the
browser through Cloudflare. One lost packet holds up everything behind it until it's resent,
so players see brief freezes, audio included. In WebRTC mode only the signalling stays on that
WebSocket. The media goes over UDP, where a lost packet delays only its own frame (resent by
NACK/RTX), and audio is a separate stream sent ahead of video. An A/B on instance 1
(2026-11-07) settled it: WebRTC "5x better", websockets latency "unplayable". Decision: vault
`5-Decisions/2026-11-07_webstations-webrtc-udp.md`; design and checks:
`1-Projects/romm-emulator-streaming/notes/webrtc-udp-transport-plan.md`.

Each instance borrows an idle GamingHub UDP forward (we have no access to X-Mansion's pfSense):

| Instance | WAN UDP port | Traefik UDP router | Borrowed from |
|---|---|---|---|
| 1 | 7787 | `ark7787` | Ark Map 5 (never set up; Ark is stopped) |
| 2 | 7783 | `ark7783` | Ark Map 3 (never set up) |
| 3 | 7784 | `ark7784` | Ark Map 3's second port |
| Forge | 7788 | `ark7788` | Ark Map 5's second port |

```
player -> X-Mansion WAN :77xx/udp -> pfSense -> Traefik VM :77xx
       -> UDP router ark77xx (hosts/traefik/config/dynamic/games-udp.yml) -> 10.0.1.8:77xx -> instance
Forge: ... -> UDP router ark7788 -> studio-gw 10.0.1.150:7788 (studio_gw_ingress forge-romm-webrtc)
       -> 10.77.0.10:7788 -> romm-webstation-forge
```

The Forge's webstation sits on the studio network, whose DNS answers only `.studio` names
(studio-gw's dnsmasq has no upstream, on purpose). So it can't resolve
`webstation-udp.ninjaprivacy.org`. Instead studio-gw looks the name up itself every 5 minutes
and publishes it as `webstation-udp.studio` (`studio_gw_published_names`, timer
`studio-gw-publish-names`). The Forge sets `WEBRTC_PUBLIC_HOST=webstation-udp.studio`, and
`40-webrtc-public-ip` and `svc-webrtc-ip-watch` work unchanged.

- **Candidate address.** `SELKIES_WEBRTC_UDP_MUX_PORT` gives all of an instance's sessions one
  UDP port. `SELKIES_WEBRTC_ICE_LITE=true` makes the server offer only its host candidate,
  rewritten to the public IP from `40-webrtc-public-ip`. The mux port must equal the WAN port,
  because the candidate carries it. The public name is `webstation-udp.ninjaprivacy.org`, a
  **DNS-only** CNAME to the DDNS record `games-udp`; `svc-webrtc-ip-watch` follows it.
- **WebRTC settings live in `x-webrtc-env`,** never in the shared `x-webstation-env`. The
  image's `init-selkies-config` treats any WebRTC setting (`SELKIES_RTC_CONFIG_JSON`,
  `SELKIES_TURN_*`, `SELKIES_STUN_*`, `SELKIES_WEBRTC_PUBLIC_IP`, ...) as "WebRTC configured".
  It then sets `SELKIES_MODE=webrtc` on an instance that doesn't set its own mode, and turns
  dual mode on unless it's set.
- **Dual mode is off.** It would let any controller-role player switch an instance's transport
  for everyone on it, and the switch outlives the session.
- **Co-op needs `47-selkies-webrtc-coop-slot`.** Without it, a player joining a session evicts the
  host's WebRTC peer (Selkies 2.0.0 registers WebRTC peers by the page's slot claim, not the
  token's). Websockets mode never had this.
- **No fallback** for players whose network blocks UDP: they can't use a WebRTC instance.
- **Traefik relays every media packet** in userspace on its 1-vCPU VM. One stream cost it
  about 3% (12% peak). Its UDP sessions idle out after 3 s; a hidden tab still resumed.
- **To roll back an instance:** drop `*webrtc-env`, its mux port and its `77xx/udp` port, and
  point its `ark77xx_svc` back at `10.0.1.9`.

## A fourth on the studio Forge

`iac/ansible/roles/forge_webstation` runs one more webstation from these same files on the
studio Forge (VM 155, RTX 5070 Ti), to compare emulation with jf's 3060 Ti: container
`romm-webstation-forge`, player path `/streaming-forge`, broker `http://10.0.1.150:3040`
(through studio-gw). A change to these files reaches it at the Forge's next `site.yml` run,
not through deploy-webstation. RomM sends sessions to it only while its live `config.yml`
lists it; during a comparison it goes first, so launches land there:

```yaml
- label: forge webstation
  protocol: webstation
  host: /streaming-forge
  subfolder: /streaming-forge
  broker_host: http://10.0.1.150:3040
  platforms: { ... same as instance 1 ... }
```

PCSX2 reads `patches.zip` only from `/usr/share/PCSX2/resources/`. The broker's own refresh installs it with `sudo`, which `DISABLE_SUDO=true` blocks, so compose sets `PCSX2_PATCHES_FETCH=false` and the cont-init script fetches it as root. It sits in the container layer, so a recreate fetches it again.

## Emulator performance defaults

`50-seed-emulators` adds these keys only where a file doesn't set them yet (`set_defaults`), so
a value someone later changes in the emulator's own menu stays (except xemu's, below). Found
while chasing stutter on the heavy systems (2026-10-12):

| Emulator | File | Keys | Why |
|---|---|---|---|
| Dolphin | `.config/dolphin-emu/GFX.ini` | `[Settings] ShaderCompilationMode = 2`, `ShaderPrecompilerThreads = 3`; `[Hardware] VSync = True`; `[Hacks] SkipDuplicateXFBs = False` | The empty default compiles every new shader synchronously, so a game hitches the first time an effect appears (worst on instances 2 and 3, whose caches start cold). Hybrid ubershaders compile in the background, on 3 threads rather than the 10 that auto picks from jf's 12 vCPUs. `WaitForShadersBeforeStarting` stays off: on a cold cache it would hold the game past the broker's 5 s delay before loading a resume state. VSync with duplicate frames presented should give 30 fps games a near-even cadence on the 60 Hz capture (untested; Dolphin can't sync to the host rate, so one repeat per ~17 s remains). |
| PCSX2 | `.config/PCSX2/inis/PCSX2.ini` | `[EmuCore/GS] VsyncEnable`, `SyncToHostRefreshRate`, `UseVSyncForTiming = true`; `[EmuCore/Speedhacks] vuThread = true` | Selkies captures at 60.000 Hz, and PCSX2's own 59.94 Hz limiter drifts against it. With these, PCSX2 paces on VSync, so the capture rate sets game speed: compose locks it with `SELKIES_FRAMERATE=60-60`. Check the emulog for `Refresh rate: Host=60… can sync and using vsync for pacing`. MTVU is PCSX2's own default on 3+ cores, but it applies it only to an ini it writes itself. |
| xemu | `.local/share/xemu/xemu/xemu.toml` | `[audio.vp] num_workers = 3` | Auto starts one voice worker per CPU xemu sees: all 12 of jf's vCPUs, not the 4 in the cpuset. Those 12 threads woke about 22,000 times a second on 4 vCPUs (container CPU pressure 11-15% with the vCPUs half idle). Auto can't be chosen from xemu's menu and kept: xemu drops default-valued keys on exit and the seed puts 3 back, so change it here. |

Compose also sets `memswap_limit` equal to `mem_limit`, so nothing in a webstation is swapped
out: with MGLRU, jf's swappiness of 10 didn't stop the kernel from swapping a running xemu,
Selkies and labwc while qBittorrent's page cache (and chdman ROM ingests on jf) filled memory.
It also locks `SELKIES_FRAMERATE` at 60 (see PCSX2 above; RetroArch and xemu pace on the same frames).

xemu emulates the Xbox CPU on one TCG thread; there is no multithreaded or KVM path. That thread
reads 93-97% of a vCPU in Shenmue II, but also ~97% at Halo's idle menu, so the figure doesn't show
whether a game is running below speed. In a live A/B on 2026-10-12, giving the thread its own
physical core on phoenix and then a vCPU of its own in the container (run-queue wait 39 -> 17 ms/s)
made no felt difference, so CPU contention isn't the cause. Whether Shenmue II actually drops below
30 fps here is unmeasured: read xemu's Debug > Video FPS during a slowdown before calling it a CPU
limit (these instances ran `surface_scale = 2` then, 3 since 2026-11-30; see "Internal resolution").

Not every freeze is server-side: on 2026-10-12, brief freezes in PCSX2 (Legaia 2, EE ~35%) and
RetroArch (Smash 64) seen from a remote client never appeared on jf, whose stream stayed
continuous. Check the client and transport (Selkies client stats, a LAN test) before tuning
emulators.

## Internal resolution

The stream is 1920x1080, so each 3D system renders at about that height and no more. Tested on jf
webstation 2 (RTX 3060 Ti) on 2026-11-30, each with a browser watching the stream: **a station
with no viewer presents only ~8 frames a second**, so a VSync-paced emulator crawls and any
measurement taken without one is void.

| System | Where it's set | Value | Measured |
|---|---|---|---|
| GameCube, Wii (Dolphin) | `50-seed-emulators`: `GFX.ini` `[Settings] InternalResolution` | 3 (was native) | F-Zero GX, Xenoblade Chronicles: 100%, 59.9 FPS; GPU 6% -> 8% |
| PS2 (PCSX2) | `50-seed-emulators`: `PCSX2.ini` `[EmuCore/GS] upscale_multiplier` | 3 (was native) | Shadow of the Colossus 100% (GPU 7% -> 17%), God of War II 100%, Jak 3 96-100% |
| Dreamcast (Flycast core) | `49-retroarch-upscale`: `reicast_internal_resolution` | 1440x1080 (was 640x480) | Sonic Adventure 2: 60 FPS; GPU 17% -> 18% |
| N64 (Mupen64Plus-Next core) | `49-retroarch-upscale`: `mupen64plus-43screensize` | 1440x1080 (was 640x480) | Mario Kart 64, Jet Force Gemini: 60 FPS; GPU 4% -> 5% |
| PS1 (SwanStation core) | `49-retroarch-upscale`: `swanstation_GPU_ResolutionScale` | 4 (was 1) | Crash Bandicoot 2: 60 FPS; GPU 4% -> 4% |
| PSP (PPSSPP) | nothing | auto | Already renders at the window's size (Daxter is sharp at 1080p, 30/30) |
| PS Vita (Vita3K) | `seed/broker-vita3k.py`: `config.yml` `resolution-multiplier` | 2 (960x544 -> 1920x1088) | to be measured |

`50-seed-emulators` only fills a gap (`set_defaults`), so on a station where the key is already
set, change it in the emulator's own file while that emulator is stopped. The RetroArch values
are pinned at every launch; change them in `49-retroarch-upscale`.

Xbox (xemu) renders at `surface_scale = 3` (was 2): Halo holds its 30 FPS at both (29.2 and
29.4-30.0 distinct frames a second, counted from the stream; xemu shows no counter), with the GPU
at 13% average and 36% peak at 3. The seed writes that value only into a fresh `xemu.toml`; on a
station that already has the file, change it there while xemu is stopped. RPCS3's
`Video: Resolution Scale` lives in each station's `config.yml` and isn't seeded.

## Wii U GamePad screen

`51-wiiu-gamepad-window` lays Wii U games out like the 3DS ones: the TV picture fullscreen and
the GamePad screen small at the middle right (480x270 at 1440,405), on top, with no title bar.
Cemu draws the GamePad in a window of its own ("GamePad View", a native Wayland window on this
image, so it's matched by title); a labwc window rule places it, and `<open_pad>true</open_pad>`
in Cemu's `settings.xml` opens it with the game.

Player 1 has to be a **Wii U GamePad** for the screen to take taps. The image ships four Pro
Controller profiles, and the broker's own GamePad profile for player 1 is written only when
`controller0.xml` is missing, bound to a name-based pad id that SDL doesn't report here (ours is
`030081b85e0400008e02000014010000`, as in the image's profiles). So the script replaces an
untouched default `controller0.xml` with the broker's GamePad profile on that id, and keeps the
default beside it as `controller0.xml.pro-default`. An edited profile is left alone; players 2-4
stay Pro Controllers. To go back on one station, copy `controller0.xml.pro-default` over
`controller0.xml` and change one byte of it (a comment will do), so the next start doesn't
replace it again.

Checked on jf webstation 2 with Mario Kart 8 (2026-11-30): both screens as described, buttons
work, and a tap on the GamePad screen with the mouse selects the menu entry under it. The Wii U
A button is the pad's east button, as before.

Azahar (3DS) needs nothing here: the image seeds `qt-config.ini` from `/defaults/azahar.ini`, which already binds the virtual pad (GUID `030081b85e0400008e02000014010000`) through SDL's controller API.

## PS Vita

Added 2026-12-03 (MetaVersig: "let's move onto PS Vita"; he OK'd Vita3K and Sony's firmware on the stations). Vita3K isn't in the image, and RomM's browser player has no Vita core, so Vita is stream-only, on jf 1-3.

- **Vita3K**: the official continuous build, staged per station by hand. Build 4503 (commit `f9e401b8`, `Vita3K-x86_64.AppImage`, sha256 `f3d59997…abee` per the GitHub release) is unpacked inside the container as abc with `--appimage-extract` (no FUSE in the container) into `/config/vita3k/4503/squashfs-root`, with `/config/vita3k/current` pointing at it. The Linux zip build needs Qt 6.11, newer than the image's.
- **Firmware**: Sony's firmware 3.74 (`PSVUPDAT.PUP`, from the playstation.com system-software page) and font package (`PSP2UPDAT.PUP`, Sony's update server), installed once per station with `AppRun --firmware <file>` into `/config/.local/share/Vita3K/Vita3K` (`os0`, `vs0`, `sa0`).
- **Games**: installed app folders in `roms/psvita/<Game (Region)>/`, made once on jf's host from Minerva's No-Intro sets:
  - **NoNpDrm dumps** go through Vita3K's own installer in a throwaway container (no network, uid 1000, no capabilities, source read-only). It decrypts the files but keeps `eboot.bin` encrypted and puts the licence only in its own data root, so the ingest keeps the licence in the folder as `sce_sys/package/work.bin`, and the launcher installs it on the station. Without it Vita3K stops with "No klic provided for encrypted App".
  - **VPK dumps** are already decrypted (no `sce_pfs/`) and are unpacked as they are, the way Vita3K's guide installs decrypted games (copy the folder into `ux0/app`). Vita3K's archive install can't take them: their leftover `sce_sys/package/work.bin` sends it into NoNpDrm decryption, which fails and deletes the files. Some are Mai dumps (`mai_moe/`), which Vita3K's guide calls unstable; Muramasa Rebirth is one and runs.
- **Controls**: the station's pads, through Selkies' interposer (see `SHARUN_ALLOW_LD_PRELOAD` above). **Touch**: the left mouse button is the front touch screen while held over the picture; a very short click can fall between two frames, so hold it briefly.
- **Tested 2026-12-03 on jf 2** (launcher loaded by hand, before this MR): Muramasa Rebirth (VPK, Mai), Guacamelee! and Bloodstained: Curse of the Moon (NoNpDrm) boot on the RTX 3060 Ti at 2x, fullscreen. Guacamelee with a viewer: pad Start opens the menu, a held click on "Options" opens it, sound reaches PulseAudio, and a new game writes `ux0/user/00/savedata/PCSE01303/SAVE.DAT`. About 1.2-1.5 GiB of container memory and under 1.7 GiB of VRAM in total.
- **To stage another station**: the staging script (agent workspace `forge-scratch/jf-vita3k-stage.sh`) checks the AppImage's sha256, unpacks it, links `current`, and installs both firmware files; it refuses while the station runs an emulator.
- To update Vita3K: stage the new build next to the old one, then move `current`.
