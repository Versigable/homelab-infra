"""forge-playd: the Forge's play sessions (design: architecture §4 "play"; vault notes/step-2b-1-plan).

Root, on the Forge (role forge_play). Every few seconds it tells the hub's broker what runs
(ready or not, and how many viewers each session has) and gets back the sessions that should
run, then makes it so:

  - a session that should run and doesn't: fetch its build from the depot by sha256 (checked),
    unpack it once into the cache (read-only to the session), and start play-s<slot>: the play
    image, the GPU, a fresh tmpfs home, the build mounted read-only, on the locked bridge,
    published on <host_ip>:<base_port + slot> for studio-gw to forward Traefik's streams to;
  - a container whose session shouldn't run, or that died: its player log is kept, the numbers
    the person tuned on the Stage are collected (the Studio Kit writes them to
    $STUDIO_OUT/tweaks.json, inside the session's tmpfs home), and it goes. The tweaks go to
    the hub with the next sync, which posts them to the MR with the play.

A session opens the game, its Stage, or one asset on its Stage: the player gets
-studio-open <game|stage|stage:id>, which the hub chose from the build's own catalogue.

Every session is recorded (vault notes/step-3c-watch-plan): once it's ready, wf-recorder inside
the container captures the session's screen (labwc, wayland-0) and the game's sound into a named
pipe in the session's own tmpfs, and this daemon reads the pipe from outside and writes it to
the Forge's disk, up to a size cap. The container gets no writable path on the host. When the
session ends, the recording is remuxed to MP4 in a throwaway container with no network, and it,
the player log and the Studio Kit's timeline ($STUDIO_OUT/timeline.jsonl) go to the depot; the
hub hears of them at the next sync. No camera.

The player's voice (vault notes/step-3c-watch-plan, "Voice"): a session lets the browser send a
microphone, off until the player turns it on in the stream's side menu. Selkies plays it into
the session's `input` sink, apart from the game's sound. The recorder's script adds a sink of
its own to the session's PulseAudio, fed by the game's sound and by the microphone's, and
wf-recorder records that: the voice is in the recording, in step with the picture. A second
recorder (ffmpeg, Opus) writes the microphone's sink alone to its own pipe, for a transcript
later; that file is kept only if it has sound in it (the microphone was on).

The transcript ("Voice", V2): once a session's files are in the depot, a voice file is written
down by whisper.cpp in a container of its own image, with no network and no capabilities, on
the CPU (the GPU is the sessions'). The model is a file the control node put on the Forge. One
at a time, and under the sessions in CPU weight. The lines go to the depot as JSON and the hub
hears of them in a later sync.

Clocks: a recorder notes when it's launched, and its file begins about 0.3 s later (measured
on the Forge with a tone, for both). A recording that was stopped by this daemon, and not cut
at its size cap, takes its start from the stop time minus its length instead, which agrees to
0.1 s. The voice file doesn't: stopped, it comes up about a second short of its real span.

Viewers are the established connections to the container's web port (Selkies' nginx, 3000)
from outside the container, read from the container's own /proc/<pid>/net/tcp.
"""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.request

from . import hub as hubmod

CONFIG_FILE = os.environ.get("FORGE_PLAYD_CONFIG", "/etc/forge-playd/playd.json")
LABEL = "studio.session"
WEB_PORT = 3000
STUDIO_OUT = "/config/studio"     # in the session's tmpfs home: where the Studio Kit writes tweaks.json
REC_FIFO = "/config/.studio-rec.fifo"
REC_LOG, REC_START = "/config/.studio-rec.log", "/config/.studio-rec.start"
VOICE_FIFO, VOICE_LOG, VOICE_START = "/config/.studio-voice.fifo", "/config/.studio-voice.log", "/config/.studio-voice.start"
VOLUME_RE = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB")
MIX_SINK = "studio_rec"                # the recording's own sink: the game's sound plus the microphone's
REC_LAG, VOICE_LAG = 0.3, 0.3          # a recorder's launch to its file's first sample
# The session's desktop user in the play image, and labwc's socket (wayland-1 is the stream's
# own compositor socket, which refuses screen capture).
REC_USER, REC_ENV = "abc", {"XDG_RUNTIME_DIR": "/config/.XDG", "WAYLAND_DISPLAY": "wayland-0", "HOME": "/config"}
REC_DEFAULTS = {"enabled": True, "fps": 30, "cq": 30, "max_bytes": 3 << 30, "audio": "output.monitor",
                "uid": 1000, "gid": 1000,
                # The player's microphone: recorded from this source, to at most this many bytes;
                # a voice file whose loudest moment is under the floor counts as silence.
                "voice": True, "voice_source": "input.monitor", "voice_max_bytes": 200 << 20, "voice_floor_db": -50.0,
                "transcribe": False, "transcribe_image": "", "transcribe_model": "", "transcribe_cpus": 6,
                "transcribe_language": "en", "transcribe_max_seconds": 7200}
# What whisper.cpp writes for sound that isn't speech: [BLANK_AUDIO], (music), *sigh*.
NOT_WORDS = re.compile(r"^(?:\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[\s.,!?-])*$")
MAX_WHISPER_BYTES = 16 << 20


def log(msg):
    print(msg, flush=True)


def docker(*args, check=True, timeout=120):
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)
    if check and r.returncode != 0:
        raise RuntimeError(f"docker {args[0]}: {r.stderr.strip()[-500:]}")
    return r.stdout.strip()


class Playd:
    def __init__(self, cfg):
        self.cfg = cfg
        self.hub = hubmod.Hub(cfg)
        self.cache = cfg["cache"]
        self.state = cfg["state"]
        for d in (self.cache, os.path.join(self.state, "sessions"), os.path.join(self.state, "logs")):
            os.makedirs(d, mode=0o755, exist_ok=True)
        self.failed = {}          # session id -> why, reported at the next sync
        self.dead = set()         # sessions reported failed; never started again
        self.collected = {}       # session id -> its tweaks (or None), until a sync takes them
        self.recorders = {}       # session id -> the processes reading its recording out of the container
        self.capped = set()       # sessions whose recording ended early (the size cap)
        self.files = {}           # session id -> its files in the depot, until a sync takes them
        self.transcripts = {}     # session id -> its transcript in the depot, until a sync takes it
        self.transcribe_lock = threading.Lock()   # one transcription at a time
        self.files_lock = threading.Lock()
        self.rec = {**REC_DEFAULTS, **(cfg.get("record") or {})}
        self.rec_root = os.path.join(self.state, "rec")
        os.makedirs(self.rec_root, mode=0o700, exist_ok=True)
        self.leftovers_done = False

    # --- what runs ------------------------------------------------------------------------------

    def containers(self):
        """Session containers: {session: {"name", "slot", "running", "pid"}}."""
        out = {}
        ids = docker("ps", "-aq", "--filter", f"label={LABEL}").split()
        if not ids:
            return out
        for c in json.loads(docker("inspect", *ids)):
            labels = c["Config"]["Labels"] or {}
            out[labels[LABEL]] = {"name": c["Name"].lstrip("/"), "slot": int(labels.get("studio.slot", -1)),
                                  "running": c["State"]["Running"], "pid": c["State"]["Pid"],
                                  "exit": c["State"].get("ExitCode")}
        return out

    @staticmethod
    def viewers(pid):
        """Established TCP connections to the web port from outside the container."""
        n = 0
        for f in ("tcp", "tcp6"):
            try:
                with open(f"/proc/{pid}/net/{f}", encoding="ascii") as fh:
                    next(fh)
                    for line in fh:
                        p = line.split()
                        local, remote, st = p[1], p[2], p[3]
                        if st != "01" or int(local.rsplit(":", 1)[1], 16) != WEB_PORT:
                            continue
                        rip = remote.rsplit(":", 1)[0]
                        if rip in ("0100007F", "00000000000000000000000001000000"):
                            continue
                        n += 1
            except (OSError, StopIteration, ValueError, IndexError):
                pass
        return n

    def ready(self, slot):
        url = f"http://{self.cfg['host_ip']}:{self.cfg['base_port'] + slot}/play/s{slot}/"
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2) as r:
                return r.status == 200
        except OSError:
            return False

    # --- builds ---------------------------------------------------------------------------------

    def build_dir(self, obj):
        """The build, unpacked once by hash, read-only to sessions."""
        dest = os.path.join(self.cache, obj)
        if os.path.isdir(os.path.join(dest, "build")):
            os.utime(dest)
            return os.path.join(dest, "build")
        tmp = dest + ".part"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp, mode=0o755)
        archive = os.path.join(tmp, "build.tar.gz")
        log(f"fetching {obj[:12]} from the depot")
        self.hub.get(obj, archive)
        with tarfile.open(archive) as tar:
            tar.extractall(os.path.join(tmp, "build"), filter="data")
        os.unlink(archive)
        os.replace(tmp, dest)
        self.trim_cache(keep=obj)
        return os.path.join(dest, "build")

    def trim_cache(self, keep):
        """Oldest unpacked builds go until the cache is under its limit; never one in use."""
        in_use = {keep} | {s.get("object") for s in getattr(self, "want", [])}
        entries = []
        for name in os.listdir(self.cache):
            p = os.path.join(self.cache, name)
            if name.endswith(".part") or not os.path.isdir(p):
                continue
            size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(p) for f in fs)
            entries.append((os.path.getmtime(p), name, p, size))
        total = sum(e[3] for e in entries)
        for _, name, p, size in sorted(entries):
            if total <= self.cfg["cache_max_bytes"]:
                break
            if name not in in_use:
                shutil.rmtree(p, ignore_errors=True)
                total -= size
                log(f"cache: removed {name[:12]}")

    # --- sessions -------------------------------------------------------------------------------

    def start(self, s):
        sid, slot = s["id"], int(s["slot"])
        build = self.build_dir(s["object"])
        exe = os.path.normpath(s["exe"])
        if exe.startswith(("/", "..")) or not os.path.isfile(os.path.join(build, exe)):
            raise RuntimeError(f"the build has no {s['exe']}")
        sdir = os.path.join(self.state, "sessions", sid)
        os.makedirs(sdir, exist_ok=True)
        target = hubmod.check_open(s.get("open") or "game")
        if not target:
            log(f"{sid}: the hub asked to open {str(s.get('open'))[:60]!r}; opening the game")
            target = "game"
        autostart = os.path.join(sdir, "autostart")
        # No exec: the image's watchdog (RESTART_APP) knows the game is running only while this
        # script's `sh` is, so the shell has to stay as the game's parent. With exec the shell was
        # gone at once; the watchdog then mostly never saw it and never watched, but when it did
        # catch it, it started a new copy every second (2026-12-02: 125 copies in one session).
        with open(autostart, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n# forge-playd: the session's game; RESTART_APP brings it back if it exits.\n"
                    "# No exec: the watchdog looks for this script's shell (see forge-playd's start()).\n"
                    f"mkdir -p {STUDIO_OUT}\n"
                    f"env STUDIO_OUT={STUDIO_OUT} /game/{shlex.quote(exe)} {self.cfg['player_args']} "
                    f"-studio-open {shlex.quote(target)} -logFile /config/player.log\n")
        os.chmod(autostart, 0o755)
        name = f"play-s{slot}"
        docker("rm", "-f", name, check=False)
        c = self.cfg
        argv = ["run", "-d", "--name", name, "--label", f"{LABEL}={sid}", "--label", f"studio.slot={slot}",
                "--runtime", "nvidia", "--gpus", "all", "--network", c["network"],
                "--shm-size", "1g", "--memory", c["mem_limit"], "--memory-swap", c["mem_limit"],
                "--pids-limit", str(c.get("pids_limit", 1024)),
                "--tmpfs", "/config:uid=1000,gid=1000,mode=0755,size=1g",
                "-v", f"{build}:/game:ro", "-v", f"{autostart}:/defaults/autostart_wayland:ro",
                "-p", f"{c['host_ip']}:{c['base_port'] + slot}:{WEB_PORT}"]
        for dev in c["devices"]:
            argv += ["--device", f"{dev}:{dev}"]
        env = {"PUID": "1000", "PGID": "1000", "TZ": "Etc/UTC", "TITLE": f"{s['game']} {s['revision'][:10]}",
               "SUBFOLDER": f"/play/s{slot}/", "NVIDIA_DRIVER_CAPABILITIES": "all", "PIXELFLUX_WAYLAND": "true",
               "HARDEN_DESKTOP": "true", "RESTART_APP": "true", "SELKIES_MANUAL_WIDTH": str(c["width"]),
               "SELKIES_MANUAL_HEIGHT": str(c["height"]), "SELKIES_SCALING_DPI": "96", "SELKIES_FRAMERATE": "60-60"}
        if self.rec["enabled"] and self.rec["voice"]:
            # The stream's side menu gets a microphone switch, off until the player turns it on.
            env["SELKIES_MICROPHONE_ENABLED"] = "true"
        for k, v in env.items():
            argv += ["-e", f"{k}={v}"]
        docker(*argv, c["image"])
        log(f"{sid}: started {s['game']}@{s['revision'][:10]} on slot {slot}")

    # --- recordings -----------------------------------------------------------------------------

    def rec_dir(self, sid):
        return os.path.join(self.rec_root, sid)

    def recorder_argv(self, name):
        """docker exec: wf-recorder writes Matroska (readable even if it's cut short) into a
        named pipe, and cat hands the pipe to this daemon as the exec's standard output.
        wf-recorder's own messages go to a file in the session, because it prints to stdout.

        The session's web port answers before labwc is up, so the recorder waits for labwc's
        socket and is started again if it quits at once (no display yet); the first one that
        runs is the recording. The pipe is held open meanwhile, so cat sees its end only when
        that recorder is done. Each start writes the time to a file: the recording's clock."""
        r = self.rec
        rec = ["wf-recorder", "-y", "-c", "h264_nvenc", "-x", "yuv420p", "-p", "preset=p4", "-p", "rc=vbr",
               "-p", f"cq={int(r['cq'])}", "-p", f"g={int(r['fps']) * 2}", "-r", str(int(r["fps"])),
               '--audio="$A"', "-m", "matroska", "-f", REC_FIFO]
        game, mic = shlex.quote(r["audio"]), shlex.quote(r["voice_source"])
        # With the voice on: one more sink, fed by the game's sound and the microphone's, which
        # only the recorder listens to. The game's sound and the stream are left as they are. If
        # PulseAudio refuses any of it, the recording has the game's sound alone.
        mix = (f"A={game}; if pactl list short sinks 2>/dev/null | grep -q -w {MIX_SINK} || "
               f"{{ pactl load-module module-null-sink sink_name={MIX_SINK} "
               f"sink_properties=device.description={MIX_SINK} rate=48000 >/dev/null 2>&1 "
               f"&& pactl load-module module-loopback source={game} sink={MIX_SINK} latency_msec=20 "
               "source_dont_move=true sink_dont_move=true >/dev/null 2>&1 "
               f"&& pactl load-module module-loopback source={mic} sink={MIX_SINK} latency_msec=20 "
               "source_dont_move=true sink_dont_move=true >/dev/null 2>&1; }; "
               f"then A={MIX_SINK}.monitor; fi; ") if r["voice"] else f"A={game}; "
        script = (f"rm -f {REC_FIFO} {REC_START}; : >{REC_LOG}; mkfifo {REC_FIFO} || exit 1; "
                  f"( exec 3>{REC_FIFO}; i=0; while [ $i -lt 90 ]; do i=$((i+1)); "
                  'if [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then '
                  f"{mix}s=$(date +%s); date +%s.%N >{REC_START}; "
                  f"{' '.join(a if a.startswith('--audio=') else shlex.quote(a) for a in rec)} >>{REC_LOG} 2>&1; rc=$?; "
                  '[ $rc -eq 0 ] && break; [ $(( $(date +%s) - s )) -ge 5 ] && break; fi; '
                  f"sleep 1; done ) & exec cat {REC_FIFO}")
        argv = ["docker", "exec", "-u", REC_USER]
        for k, v in REC_ENV.items():
            argv += ["-e", f"{k}={v}"]
        return argv + [name, "sh", "-c", script]

    def voice_argv(self, name):
        """docker exec: ffmpeg writes the session's microphone sink as Ogg Opus into its own named
        pipe, read out the same way as the recording. It waits for PulseAudio to have the source."""
        src = shlex.quote(self.rec["voice_source"])
        script = (f"rm -f {VOICE_FIFO} {VOICE_START}; : >{VOICE_LOG}; mkfifo {VOICE_FIFO} || exit 1; "
                  f"( exec 3>{VOICE_FIFO}; i=0; while [ $i -lt 90 ]; do i=$((i+1)); "
                  f"if pactl list short sources 2>/dev/null | grep -q -F {src}; then "
                  f"s=$(date +%s); date +%s.%N >{VOICE_START}; "
                  f"ffmpeg -nostdin -v error -y -f pulse -i {src} -ac 1 -c:a libopus -b:a 32k -f ogg {VOICE_FIFO} "
                  f">>{VOICE_LOG} 2>&1; rc=$?; "
                  '[ $rc -eq 0 ] && break; [ $(( $(date +%s) - s )) -ge 5 ] && break; fi; '
                  f"sleep 1; done ) & exec cat {VOICE_FIFO}")
        argv = ["docker", "exec", "-u", REC_USER]
        for k, v in REC_ENV.items():
            argv += ["-e", f"{k}={v}"]
        return argv + [name, "sh", "-c", script]

    def start_recording(self, sid, name):
        """Once per session: a session whose recording was cut (this daemon restarted) keeps
        what it has."""
        d = self.rec_dir(sid)
        if not self.rec["enabled"] or sid in self.recorders or os.path.exists(os.path.join(d, "rec.mkv")):
            return
        os.makedirs(d, mode=0o700, exist_ok=True)
        with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"start": time.time()}, f)
        with open(os.path.join(d, "rec.mkv"), "wb") as out:
            src = subprocess.Popen(self.recorder_argv(name), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   stdin=subprocess.DEVNULL)
            # head stops at the cap. Docker goes on draining the exec's output, so the recorder
            # never meets a closed pipe: recording_capped() tells it to stop.
            cap = subprocess.Popen(["head", "-c", str(int(self.rec["max_bytes"]))], stdin=src.stdout, stdout=out,
                                   stderr=subprocess.DEVNULL)
            src.stdout.close()
        procs = [src, cap]
        if self.rec["voice"]:
            with open(os.path.join(d, "voice.ogg"), "wb") as out:
                vsrc = subprocess.Popen(self.voice_argv(name), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL)
                vcap = subprocess.Popen(["head", "-c", str(int(self.rec["voice_max_bytes"]))], stdin=vsrc.stdout,
                                        stdout=out, stderr=subprocess.DEVNULL)
                vsrc.stdout.close()
            procs += [vsrc, vcap]
        self.recorders[sid] = tuple(procs)
        log(f"{sid}: recording" + (" (and the microphone's sink)" if self.rec["voice"] else ""))

    def recording_capped(self, sid, name):
        """A recording that reached its size cap (or whose reader ended any other way while the
        session runs on): the recorder inside stops too, instead of encoding into nothing."""
        procs = self.recorders.get(sid)
        if not procs or procs[1].poll() is None or sid in self.capped:
            return
        self.capped.add(sid)
        subprocess.run(["docker", "exec", name, "pkill", "-INT", "-x", "wf-recorder"],
                       capture_output=True, check=False, timeout=20)
        log(f"{sid}: the recording stopped before the session did (its size cap is {int(self.rec['max_bytes'])} bytes)")

    def stop_recording(self, sid, name, running):
        """Ask the recorder to finish its file, then wait for the reader to see the end."""
        procs = self.recorders.pop(sid, None)
        capped = sid in self.capped
        self.capped.discard(sid)
        if running:
            # When the recorder is told to stop: with the recording's length, its real start.
            # Not for one that ended earlier, at its cap.
            if procs and not capped and procs[1].poll() is None:
                try:
                    with open(os.path.join(self.rec_dir(sid), "rec.stop"), "w", encoding="ascii") as f:
                        f.write(repr(time.time()))
                except OSError:
                    pass
            for prog in ("wf-recorder", "ffmpeg"):
                subprocess.run(["docker", "exec", name, "pkill", "-INT", "-x", prog],
                               capture_output=True, check=False, timeout=20)
        for p in procs or ():
            try:
                p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    @staticmethod
    def read_out(name, path, limit):
        """A file from the session's tmpfs home (docker cp can't see a tmpfs), at most limit
        bytes, or None."""
        try:
            r = subprocess.run(["docker", "exec", name, "head", "-c", str(limit), path],
                               capture_output=True, timeout=30, check=False)
        except subprocess.TimeoutExpired:
            return None
        return r.stdout if r.returncode == 0 and r.stdout else None

    def keep_session_files(self, sid, name):
        """Before the container goes: its player log and the kit's timeline, beside the recording."""
        d = self.rec_dir(sid)
        os.makedirs(d, mode=0o700, exist_ok=True)
        for src, dest, limit in (("/config/player.log", "player.log", hubmod.MAX_LOG_BYTES),
                                 (f"{STUDIO_OUT}/timeline.jsonl", "timeline.jsonl", hubmod.MAX_TIMELINE_BYTES),
                                 (REC_START, "rec.start", 64), (REC_LOG, "rec.log", 64 << 10),
                                 (VOICE_START, "voice.start", 64)):
            raw = self.read_out(name, src, limit)
            if raw:
                with open(os.path.join(d, dest), "wb") as f:
                    f.write(raw)

    def remux(self, d):
        """rec.mkv -> out/rec.mp4 (nothing re-encoded, index first so a browser can seek), in a
        container from the play image with no network, no capabilities and the session's files
        read-only. The voice file is listened to there too: voiced is its length in seconds if
        it has sound in it, else None. Returns (path, seconds, voiced), or (None, why, None)."""
        r = self.rec
        out = os.path.join(d, "out")
        os.makedirs(out, mode=0o700, exist_ok=True)
        os.chown(out, r["uid"], r["gid"])
        os.chmod(os.path.join(d, "rec.mkv"), 0o644)
        base = ["docker", "run", "--rm", "--network", "none", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--memory", "1g", "--cpus", "2",
                "--user", f"{r['uid']}:{r['gid']}", "-v", f"{d}/rec.mkv:/in/rec.mkv:ro", "-v", f"{out}:/out"]
        voice = os.path.join(d, "voice.ogg")
        voiced = None
        if os.path.isfile(voice) and os.path.getsize(voice):
            os.chmod(voice, 0o644)
            base += ["-v", f"{voice}:/in/voice.ogg:ro"]
            v = subprocess.run(base + ["--entrypoint", "ffmpeg", self.cfg["image"], "-nostdin", "-v", "info", "-i",
                                       "/in/voice.ogg", "-af", "volumedetect", "-f", "null", "-"],
                               capture_output=True, text=True, timeout=600, check=False)
            m = VOLUME_RE.search(v.stderr or "")
            if m and float(m.group(1)) > float(r["voice_floor_db"]):
                vp = subprocess.run(base + ["--entrypoint", "ffprobe", self.cfg["image"], "-v", "error", "-show_entries",
                                            "format=duration", "-of", "csv=p=0", "/in/voice.ogg"],
                                    capture_output=True, text=True, timeout=120, check=False)
                try:
                    voiced = round(float(vp.stdout.strip()), 1)
                except ValueError:
                    voiced = 0.0
        mp4 = os.path.join(out, "rec.mp4")
        x = subprocess.run(base + ["--entrypoint", "ffmpeg", self.cfg["image"], "-v", "error", "-y", "-i",
                                   "/in/rec.mkv", "-c", "copy", "-movflags", "+faststart", "/out/rec.mp4"],
                           capture_output=True, text=True, timeout=900, check=False)
        if x.returncode != 0 or not os.path.isfile(mp4) or not os.path.getsize(mp4):
            return None, (x.stderr.strip() or "no output")[-300:], None
        p = subprocess.run(base + ["--entrypoint", "ffprobe", self.cfg["image"], "-v", "error", "-show_entries",
                                   "format=duration", "-of", "csv=p=0", "/out/rec.mp4"],
                           capture_output=True, text=True, timeout=120, check=False)
        try:
            seconds = round(float(p.stdout.strip()), 1)
        except ValueError:
            seconds = None
        return mp4, seconds, voiced

    @staticmethod
    def sha256(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()

    def finish_files(self, sid):
        """In its own thread, after the container is gone: the recording as MP4, the player log
        and the timeline go to the depot, and the next sync tells the hub. The session's
        directory goes once the depot has them; a failure leaves it for the daemon's next start."""
        d = self.rec_dir(sid)
        files, voiced = {}, None
        try:
            mkv = os.path.join(d, "rec.mkv")
            if os.path.isfile(mkv) and os.path.getsize(mkv):
                mp4, seconds, voiced = self.remux(d)
                if mp4:
                    sha = self.sha256(mp4)
                    self.hub.put(mp4, sha)
                    start = self.recording_start(d, seconds)
                    files.update(recording=sha, recording_seconds=seconds, recording_start=start)
                    log(f"{sid}: recording {sha[:12]} in the depot ({os.path.getsize(mp4) / 1e6:.1f} MB, {seconds} s"
                        + (", with the player's voice)" if voiced is not None else ")"))
                    if voiced is not None:
                        voice = os.path.join(d, "voice.ogg")
                        vsha = self.sha256(voice)
                        self.hub.put(voice, vsha)
                        files.update(voice=vsha, voice_start=self.voice_start(d))
                else:
                    files["note"] = f"the recording couldn't be read: {seconds}"[:200]
                    log(f"{sid}: {files['note']}")
            elif os.path.isfile(mkv):
                files["note"] = f"the recorder wrote nothing: {self.recorder_said(d)}"[:200]
                log(f"{sid}: {files['note']}")
            for fn, key in (("player.log", "log"), ("timeline.jsonl", "timeline")):
                p = os.path.join(d, fn)
                if os.path.isfile(p) and os.path.getsize(p):
                    sha = self.sha256(p)
                    self.hub.put(p, sha)
                    files[key] = sha
        except Exception as e:  # noqa: BLE001 - kept on disk; the daemon's next start tries again
            log(f"{sid}: its files didn't reach the depot: {e}")
            return
        if files:
            with self.files_lock:
                self.files[sid] = files
        # The recording is on the session's page by now. The transcript follows when it's written.
        if files.get("voice"):
            try:
                t0 = time.time()
                path, lines = self.transcribe(sid, d, voiced)
                if path:
                    sha = self.sha256(path)
                    self.hub.put(path, sha)
                    with self.files_lock:
                        self.transcripts[sid] = sha
                    log(f"{sid}: transcript {sha[:12]} in the depot ({lines} lines, written in {time.time() - t0:.0f} s)")
            except Exception as e:  # noqa: BLE001 - the session keeps its voice; only the transcript is missing
                log(f"{sid}: no transcript: {e}")
        shutil.rmtree(d, ignore_errors=True)

    def transcribe(self, sid, d, voiced):
        """voice.ogg -> transcript.json: {"version": 1, "model": name, "lines": [{"from", "to",
        "text"}]}, seconds on the voice file's clock. Returns (path, lines), or (None, 0) when
        the transcriber is off or heard no words."""
        r = self.rec
        model, image, lang = r["transcribe_model"], r["transcribe_image"], str(r["transcribe_language"])
        if not (r["transcribe"] and image and model and os.path.isfile(model)):
            return None, 0
        if not re.fullmatch(r"[a-z]{2,3}|auto", lang):
            raise ValueError(f"transcribe_language {lang!r} isn't a language code")
        cpus, out = max(int(r["transcribe_cpus"]), 1), os.path.join(d, "out")
        limit = int(r["transcribe_max_seconds"])
        name = f"transcribe-{sid}"
        script = (f"ffmpeg -nostdin -v error -y -i /in/voice.ogg -t {limit} -ar 16000 -ac 1 -c:a pcm_s16le /out/voice.wav "
                  f"&& whisper-cli -m /model.bin -f /out/voice.wav -t {cpus} -l {lang} -oj -of /out/whisper -np >/dev/null")
        argv = ["docker", "run", "--rm", "--name", name, "--network", "none", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--memory", "4g", "--cpus", str(cpus), "--cpu-shares", "128",
                "--user", f"{r['uid']}:{r['gid']}", "-v", f"{d}/voice.ogg:/in/voice.ogg:ro", "-v", f"{model}:/model.bin:ro",
                "-v", f"{out}:/out", "--entrypoint", "sh", image, "-c", script]
        with self.transcribe_lock:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)
            try:
                # Around half the voice's length on six cores; four times it is a stuck run.
                x = subprocess.run(argv, capture_output=True, text=True, check=False,
                                   timeout=600 + 4 * min(int(voiced or 0), limit))
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)
                raise
        raw = os.path.join(out, "whisper.json")
        if x.returncode != 0 or not os.path.isfile(raw):
            raise RuntimeError((x.stderr.strip() or f"the transcriber exited with {x.returncode}")[-300:])
        if os.path.getsize(raw) > MAX_WHISPER_BYTES:
            raise RuntimeError("the transcriber's output is too large to be a transcript")
        with open(raw, encoding="utf-8", errors="replace") as f:
            doc = json.load(f)
        lines = []
        for seg in doc.get("transcription") or []:
            off, text = seg.get("offsets") or {}, " ".join(str(seg.get("text") or "").split())
            if not text or NOT_WORDS.match(text) or len(lines) >= hubmod.MAX_LINES:
                continue
            try:
                a, b = float(off["from"]) / 1000, float(off["to"]) / 1000
            except (KeyError, TypeError, ValueError):
                continue
            lines.append({"from": round(a, 2), "to": round(b, 2), "text": text[:hubmod.MAX_LINE_TEXT]})
        if not lines:
            return None, 0
        path = os.path.join(d, "transcript.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "model": os.path.basename(model), "lines": lines}, f, ensure_ascii=False)
        return path, len(lines)

    @staticmethod
    def stopped_at(d):
        try:
            with open(os.path.join(d, "rec.stop"), encoding="ascii") as f:
                return float(f.read().strip())
        except (OSError, ValueError):
            return None

    @staticmethod
    def recording_start(d, seconds=None):
        """When the recording began (epoch seconds). Best: when it was stopped, minus its length.
        Else the recorder's own note of its launch plus its usual lag; failing that (a container
        that died early), when this daemon asked for it, which is a few seconds early."""
        stop = Playd.stopped_at(d)
        if stop and seconds:
            return stop - seconds
        try:
            with open(os.path.join(d, "rec.start"), encoding="ascii") as f:
                return float(f.read().strip()) + REC_LAG
        except (OSError, ValueError):
            pass
        try:
            with open(os.path.join(d, "meta.json"), encoding="utf-8") as f:
                return float(json.load(f)["start"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def voice_start(d):
        """When the voice file began (epoch seconds): its recorder's note of its launch plus its
        usual lag, or None."""
        try:
            with open(os.path.join(d, "voice.start"), encoding="ascii") as f:
                return float(f.read().strip()) + VOICE_LAG
        except (OSError, ValueError):
            return None

    @staticmethod
    def recorder_said(d):
        """The recorder's last line, for a session that got no recording."""
        try:
            with open(os.path.join(d, "rec.log"), encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
            return lines[-1] if lines else "it said nothing"
        except OSError:
            return "its messages weren't kept"

    def finish_leftovers(self, have):
        """Once, at the first tick: sessions whose files were still here when the daemon last
        stopped, and whose containers are gone."""
        self.leftovers_done = True
        for sid in os.listdir(self.rec_root):
            if sid not in have and re.fullmatch(r"[0-9a-f]{16}", sid):
                shutil.rmtree(os.path.join(self.rec_root, sid, "out"), ignore_errors=True)
                log(f"{sid}: files left from before; sending them")
                threading.Thread(target=self.finish_files, args=(sid,), daemon=True).start()

    @staticmethod
    def collect_tweaks(name):
        """The session's tweaks.json, read inside the container before it goes: its home is a
        tmpfs, gone with it. None when there are none or they can't be read. Checked here, and
        again by the hub."""
        try:
            # head -c, not cat: the build wrote this file, so read no more than a real one can be.
            r = subprocess.run(["docker", "exec", name, "head", "-c", str(4 * hubmod.MAX_TWEAKS_BYTES + 1),
                                f"{STUDIO_OUT}/tweaks.json"], capture_output=True, timeout=20, check=False)
        except subprocess.TimeoutExpired:
            return None
        if r.returncode != 0 or not r.stdout or len(r.stdout) > 4 * hubmod.MAX_TWEAKS_BYTES:
            return None
        try:
            t = hubmod.check_tweaks(json.loads(r.stdout))
        except (ValueError, RecursionError):
            return None
        return t if t and t["assets"] else None

    def stop(self, sid, info, why):
        """End the recording, collect the Stage tweaks, keep the player log and the timeline,
        then remove the container and the session's files. The recording and the kept files go
        to the depot from a thread of their own."""
        self.stop_recording(sid, info["name"], info.get("running"))
        self.collected[sid] = self.collect_tweaks(info["name"]) if info.get("running") else None
        if self.collected[sid]:
            log(f"{sid}: collected tweaks for {len(self.collected[sid]['assets'])} asset(s)")
        if info.get("running"):
            self.keep_session_files(sid, info["name"])
        # The Forge's own copy of the log, for a failed session's report. (Until 2026-11 this
        # was `docker cp`, which can't read the session's tmpfs home, so no log was ever kept.)
        try:
            shutil.copyfile(os.path.join(self.rec_dir(sid), "player.log"),
                            os.path.join(self.state, "logs", f"{sid}.log"))
        except OSError:
            pass
        docker("rm", "-f", info["name"], check=False)
        if os.path.isdir(self.rec_dir(sid)):
            threading.Thread(target=self.finish_files, args=(sid,), daemon=True).start()
        shutil.rmtree(os.path.join(self.state, "sessions", sid), ignore_errors=True)
        logs = sorted(os.listdir(os.path.join(self.state, "logs")),
                      key=lambda f: os.path.getmtime(os.path.join(self.state, "logs", f)))
        for f in logs[:-50]:
            os.unlink(os.path.join(self.state, "logs", f))
        log(f"{sid}: removed ({why})")

    def tail(self, sid):
        try:
            with open(os.path.join(self.state, "logs", f"{sid}.log"), encoding="utf-8", errors="replace") as f:
                return "".join(f.readlines()[-12:])
        except OSError:
            return ""

    # --- the loop -------------------------------------------------------------------------------

    def tick(self):
        have = self.containers()
        if not self.leftovers_done:
            self.finish_leftovers(have)
        running, gone = {}, {}
        for sid, info in have.items():
            if info["running"]:
                running[sid] = {"ready": self.ready(info["slot"]), "viewers": self.viewers(info["pid"])}
                if running[sid]["ready"]:
                    try:
                        self.start_recording(sid, info["name"])
                        self.recording_capped(sid, info["name"])
                    except Exception as e:  # noqa: BLE001 - a session plays on without a recording
                        log(f"{sid}: couldn't start recording: {e}")
            else:
                gone[sid] = info
        for sid, info in gone.items():           # a container that died: its session failed
            self.stop(sid, info, f"exited with {info['exit']}")
            if sid not in self.dead:
                self.failed[sid] = f"the play container exited ({info['exit']})\n{self.tail(sid)}"
        collected = dict(self.collected)
        with self.files_lock:
            files = {k: dict(v) for k, v in self.files.items()}
            said = dict(self.transcripts)
        for k, sha in said.items():              # with its session's files, or after them
            files.setdefault(k, {})["transcript"] = sha
        report = {"running": running, "failed": self.failed, "collected": collected, "files": files}
        want = self.hub.call("POST", "/v1/forge/sync", report, timeout=15)["sessions"]
        self.dead |= set(self.failed)
        self.failed = {}
        for sid in collected:                    # taken; anything collected since waits for the next
            self.collected.pop(sid, None)
        with self.files_lock:
            for sid in files:
                self.files.pop(sid, None)
            for sid in said:
                self.transcripts.pop(sid, None)
        self.want = want
        wanted = {s["id"] for s in want}
        for sid, info in have.items():
            if sid not in wanted and sid not in gone:
                self.stop(sid, info, "the session ended")
        for s in want:
            if s["id"] in running or s["id"] in self.dead:
                continue
            try:
                self.start(s)
            except Exception as e:  # noqa: BLE001 - one bad session must not stop the others
                log(f"{s['id']}: couldn't start: {e}")
                self.failed[s["id"]] = f"couldn't start: {e}"[:2000]

    def loop(self):
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must survive anything one tick hits
                log("tick failed:\n" + traceback.format_exc())
                time.sleep(10)
            time.sleep(self.cfg.get("poll_seconds", 2))


def main():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    p = Playd(cfg)
    log(f"forge-playd: {cfg['slots']} slots from :{cfg['base_port']}, image {cfg['image']}, "
        f"hub {cfg['hub']['url']} as {p.hub.whoami()['name']}")
    p.loop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
