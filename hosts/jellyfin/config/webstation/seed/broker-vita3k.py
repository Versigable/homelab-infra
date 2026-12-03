"""PS Vita via Vita3K, added to the romm-broker by homelab-infra cont-init 54-vita3k.

The image ships no Vita emulator, so this launcher and the Vita3K build it starts are both
homelab additions (MetaVersig, 2026-12-03: "let's move onto PS Vita").

Layout:
    * Vita3K itself sits unpacked in `/config/vita3k/current/` (`AppRun`, the AppImage's
      squashfs-root), staged per station from jf's host; firmware and fonts are installed into
      its data root once per station.
    * Games are folders in the read-only library, `roms/psvita/<Game>/`, holding an installed
      app (`eboot.bin`, `sce_sys/param.sfo`, ...) whose files are decrypted. Nothing is copied per
      station: launch links `ux0/app/<TITLEID>` in Vita3K's data root to that folder.
    * NoNpDrm games keep an encrypted eboot.bin and their licence as `sce_sys/package/work.bin`;
      launch installs that as `ux0/license/<TITLEID>/<CONTENT_ID>.rif`, where Vita3K reads the key.
    * Saves are the Vita's own save data, `ux0/user/00/savedata/<TITLEID>`. There are no save
      states. Every title's saves are cleared before each restore (pooled stations), and the
      exit dump ships the whole tree (cont-init 45 lists psvita).

Vita3K is started with `--frontend sdl` (a plain window that runs the app given by `-r` and
quits with it), fullscreen. Its config.yml gets a few keys pinned before every launch.
"""

import logging
import os
import re
import struct
import tempfile
from pathlib import Path
from typing import Any, Optional

from .base import Emulator, base_launch_env

log = logging.getLogger(__name__)

VITA3K_DIR = Path(os.environ.get("VITA3K_DIR", "/config/vita3k/current"))
"""The unpacked Vita3K AppImage (squashfs-root), or a link to it."""
DATA_DIR = Path("/config/.local/share/Vita3K/Vita3K")
"""Vita3K's data root (its default pref path under HOME=/config): os0, vs0, sa0, ux0, ..."""
CONFIG_FILE = Path("/config/.config/Vita3K/config.yml")
APP_DIR = DATA_DIR / "ux0" / "app"
SAVE_SUBTREE = "ux0/user/00/savedata"
NVIDIA_ICD = Path("/etc/vulkan/icd.d/nvidia_icd.json")
TITLE_ID_RE = re.compile(r"^[A-Z]{4}\d{5}$")

CONFIG_PINS = {
    # 960x544 doubled: 1920x1088, which the 1080p stream scales down by one pixel row.
    "resolution-multiplier": "2",
    "boot-apps-full-screen": "true",
    "show-live-area-screen": "false",
    "discord-rich-presence": "false",
    # On by default in Vita3K's config; it slows every frame and only helps debugging.
    "validation-layer": "false",
    "initial-setup": "false",
    "pref-path": '""',
}
"""Top-level config.yml keys set before every launch (Vita3K keeps unknown edits otherwise)."""


def read_title_id(sfo: Path) -> Optional[str]:
    """The TITLE_ID entry of a PARAM.SFO, or None when the file is not one or lacks it.

    Format: magic b"\\0PSF", version, key table offset, data table offset, entry count, then
    16-byte entries (key offset u16, format u16, length u32, max length u32, data offset u32).
    """
    try:
        raw = sfo.read_bytes()[: 64 * 1024]
        if raw[:4] != b"\x00PSF" or len(raw) < 20:
            return None
        key_start, data_start, count = struct.unpack_from("<III", raw, 8)
        for i in range(min(count, 256)):
            key_off, _fmt, length, _max, data_off = struct.unpack_from("<HHIII", raw, 20 + i * 16)
            k0 = key_start + key_off
            key = raw[k0 : raw.index(b"\x00", k0)].decode("ascii", "replace")
            if key == "TITLE_ID":
                d0 = data_start + data_off
                value = raw[d0 : d0 + length].split(b"\x00", 1)[0].decode("ascii", "replace")
                return value if TITLE_ID_RE.match(value) else None
    except (OSError, ValueError, struct.error) as exc:
        log.warning("vita3k: could not read %s: %s", sfo, exc)
    return None


def _app_root(path: Path) -> Optional[Path]:
    """The installed-app folder for `path`: itself, or its only child holding sce_sys/param.sfo."""
    try:
        if (path / "sce_sys" / "param.sfo").is_file():
            return path
        kids = [p for p in path.iterdir() if p.is_dir() and (p / "sce_sys" / "param.sfo").is_file()]
    except OSError as exc:
        log.warning("vita3k: could not search %s: %s", path, exc)
        return None
    return kids[0] if len(kids) == 1 else None


def _pin_config() -> None:
    """Set CONFIG_PINS in Vita3K's config.yml, keeping every other line; written atomically."""
    try:
        lines = CONFIG_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = ["---"]
    done = set()
    for i, line in enumerate(lines):
        m = re.match(r"^([a-z0-9_-]+):", line)
        if m and m.group(1) in CONFIG_PINS:
            lines[i] = f"{m.group(1)}: {CONFIG_PINS[m.group(1)]}"
            done.add(m.group(1))
    lines += [f"{k}: {v}" for k, v in CONFIG_PINS.items() if k not in done]
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CONFIG_FILE.parent, prefix=".config.yml.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, CONFIG_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _link_app(title_id: str, target: Path) -> Path:
    """Point ux0/app/<title_id> at the library folder; an installed (real) folder is left alone."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    link = APP_DIR / title_id
    if link.exists() and not link.is_symlink():
        log.info("vita3k: %s is an installed copy, booting it instead of %s", link, target)
        return link
    if link.is_symlink() and os.readlink(link) == str(target):
        return link
    tmp = APP_DIR / f".{title_id}.{os.getpid()}.lnk"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target, target_is_directory=True)
    os.replace(tmp, link)
    log.info("vita3k: linked %s -> %s", link, target)
    return link


def _install_license(title_id: str, app: Path) -> None:
    """Install the app's licence (sce_sys/package/work.bin) as ux0/license/<TITLEID>/<CONTENT_ID>.rif.

    NoNpDrm games keep an encrypted eboot.bin that Vita3K decrypts at load with the licence's key; without the
    licence it stops with "No klic provided for encrypted App". Vita3K's installer copies the licence to that path
    (license.cpp copy_license), but the library holds only the app folder, so the ingest keeps it as work.bin and
    this puts it where Vita3K looks. A licence without a content ID (decrypted dumps carry a zeroed one) or for
    another title is skipped; an identical one already installed is left alone.
    """
    try:
        rif = (app / "sce_sys" / "package" / "work.bin").read_bytes()
    except OSError:
        return
    content_id = rif[0x10:0x40].split(b"\x00", 1)[0].decode("ascii", "replace") if len(rif) == 512 else ""
    if content_id[7:16] != title_id:
        if content_id:
            log.warning("vita3k: licence in %s is for %s, not %s; not installed", app, content_id, title_id)
        return
    dest = DATA_DIR / "ux0" / "license" / title_id / f"{content_id}.rif"
    if dest.is_file() and dest.read_bytes() == rif:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".rif.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(rif)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    log.info("vita3k: licence installed: %s", dest)


class Vita3k(Emulator):
    """PS Vita via Vita3K's SDL frontend, stopped with SIGTERM (SDL turns it into a quit).

    Attributes:
        name: Registry key, `vita3k`.
        save_root: Vita3K's data root.
        save_subtrees: The Vita's save data for every title.
        clears_stale_saves: On; activate empties the save data before the restore.
    """

    name = "vita3k"
    display_name = "Vita3K"
    save_root = DATA_DIR
    save_subtrees = (SAVE_SUBTREE,)
    clears_stale_saves = True
    log_path = Path("/config/vita3k.log")
    term_timeout = float(os.environ.get("VITA3K_STOP_WAIT", "10"))

    def __init__(self) -> None:
        super().__init__()
        self._title_id: Optional[str] = None

    def clear_working_slot(self, excluded: tuple[str, ...] = ()) -> None:
        """Empty ux0/user/00/savedata before the restore: a pooled station keeps no player's saves."""
        (DATA_DIR / SAVE_SUBTREE).mkdir(parents=True, exist_ok=True)
        self._clear_save_subtrees(excluded)

    def resolve_rom_file(self, path: Path) -> Optional[Path]:
        """The installed-app folder to boot for `path` (a game folder, or eboot.bin inside one)."""
        if path.is_file() and path.name.lower() == "eboot.bin":
            path = path.parent
        if not path.is_dir():
            return None
        root = _app_root(path)
        if root is None or read_title_id(root / "sce_sys" / "param.sfo") is None:
            log.warning("vita3k: no installed app with a TITLE_ID under %s", path)
            return None
        return root

    def launch(self, rom_path: Path, resume_slot: Optional[int]) -> None:
        """Link the game into ux0/app, pin the config and start Vita3K fullscreen on it.

        Raises:
            FileNotFoundError: Vita3K is not staged on this station.
            ValueError: The folder has no readable TITLE_ID.
        """
        self.stop()
        binary = VITA3K_DIR / "AppRun"
        if not binary.is_file():
            raise FileNotFoundError(f"Vita3K is not staged on this station ({binary} missing)")
        title_id = read_title_id(rom_path / "sce_sys" / "param.sfo")
        if title_id is None:
            raise ValueError(f"no TITLE_ID in {rom_path}/sce_sys/param.sfo")
        if resume_slot is not None:
            log.info("vita3k has no save states, resume_slot %s ignored", resume_slot)
        self._title_id = title_id
        _link_app(title_id, rom_path)
        _install_license(title_id, rom_path)
        _pin_config()
        env = base_launch_env()
        env["HOME"] = "/config"
        env["XDG_CONFIG_HOME"] = "/config/.config"
        env["XDG_DATA_HOME"] = "/config/.local/share"
        # The station's pads (and fake libudev) reach emulators through Selkies' LD_PRELOAD interposer; sharun, the
        # AppImage's launcher, drops LD_PRELOAD unless told otherwise, and Vita3K then sees no controller (12-03).
        env["SHARUN_ALLOW_LD_PRELOAD"] = "1"
        if NVIDIA_ICD.is_file():
            # The AppImage bundles its own Vulkan loader (sharun), which ignores /etc/vulkan/icd.d
            # and lands on Mesa's CPU renderer, as Eden's did; this names the NVIDIA driver.
            env.setdefault("VK_DRIVER_FILES", str(NVIDIA_ICD))
        log.info("launching vita3k (title=%s, app=%s)", title_id, rom_path)
        self._spawn([str(binary), "--frontend", "sdl", "-F", "-r", title_id], env)

    def save_and_exit(self, slot: Optional[int]) -> dict[str, Any]:
        """Stop Vita3K; the game's saves are already on disk, and the dump ships the whole tree."""
        self.stop()
        return {"state_saved": None, "state_slot": None, "state_file": None}
