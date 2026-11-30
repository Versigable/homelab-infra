"""studio-hubd: the hub's daemon (design: architecture §5; vault notes/step-2b-1-plan).

Runs as studio-hub (role studio_hub), with two listeners:

  :8443  cells and the Forge, over mutual TLS. A caller is the CN of a certificate the hub's
         CA signed, and must connect from that host's address (hub.json "clients", from the
         inventory). The depot lives here: immutable objects by sha256, and build manifests,
         each tied to the person whose cell uploaded it.
  :8080  the portal. Only Traefik reaches it (through studio-gw), after Authentik, so the
         person is X-authentik-username, trusted from Traefik's address only. Traefik also
         asks it (forwardAuth, /auth/stream) before every request to a play slot.

The broker: a person presses Play, the hub records a session on a free slot, and the Forge's
forge-playd, which syncs every few seconds, starts it and reports it ready and how many viewers
it has. A session ends when its person ends it, after idle_minutes with no viewer, at
cap_hours, or if it never starts. A session someone watched becomes play evidence, which the
uploading cell's studio-agentd posts to the MR.

The Stage: a build's manifest carries the catalogue of Stage assets its game registered with
the Studio Kit. The portal offers Play (the game), the Stage, and each asset; the session
records which, and the Forge starts the player with -studio-open. The numbers the person tunes
on the Stage come back from the Forge when the session ends and travel with the play evidence.

Recordings (vault notes/step-3c-watch-plan): the Forge records every session and, when it
ends, uploads the recording, the player log and the Studio Kit's timeline, then names them in
its sync. An ended session's page plays the recording to anyone on the portal, with the
timeline's events as links into it. Session files are kept session_days, then removed.

Playtest notes (vault notes/playtest-notes-plan): a cell may also list the sessions its own
person played (GET /v1/played) and download their files, whichever cell built what they
played. Their desk drafts a playtest note from what they said; they saw and said all of it.

Prototypes (vault notes/prototype-lane-plan): a cell's `prototype` job publishes a mechanic as
one HTML file with everything inside it. The file is an object in the depot; POST
/v1/prototypes names it (game, issue, revision, a note) and it becomes that issue's next
version. The portal lists prototypes and shows one in a frame. The file is code an agent wrote
from an issue's text, so the browser is told to treat it as a stranger: it is served only into
that frame, with a Content-Security-Policy that sandboxes it without the portal's origin and
lets it load and call nothing. Kept prototype_days from an issue's newest version.

The portal's pages: what they look like is portal_ui's (and portal_static's stylesheet); who
may see what, and the rows a page is drawn from, are here. The overview leads with what's
ready to play (each open MR's newest build, and whether anyone has played it yet), the Forge's
slots, the newest sessions and prototypes, and what happened. Then a page per game, MR and
build; every watched session with its recording, what was said and what was tuned beside it;
the prototypes; and a search over all of it, including what people said while playing. The
frame around every page shows the play slots in use and when the Forge and each cell last
spoke to the hub. Every action is a link or a form, and works with no script.

The portal's script (portal_static/portal.js) adds what a link can't: a time in a transcript
seeks the recording in place and the line being said is marked; Ctrl+K goes to anything or
presses Play; the play slots and "the studio changed" arrive without a reload (GET /live.json
every few seconds while a page is in view; GET /index.json for the go-to list). A page's
policy names that one file by its whole address, hash included: nothing inline, nothing else
from this hostname (the play streams and the cells' terminals share it), and Trusted Types, so
the script can't turn a title or a transcript into markup. The page that frames a prototype
runs no script at all.

Playing: a running session's page (/s/<id>, its person's alone) is the stream itself, in a frame
that fills the window over a bar of the portal's own: back to the studio (the session keeps
running), this build's page, how long it has run, and End. Its policy lets it frame that one
slot's stream path and nothing else. The stream is the Forge's fixed Selkies page, which this
hostname already serves; the portal's script never reaches into it. Every other page of the
person's shows a strip with the way back to the session and its End.

State on the depot disk (/srv/depot): objects/<ab>/<sha256>, tmp/, and depot.db (SQLite).
MR builds expire after build_days; an object goes once no build and no session refers to it.
"""

import base64
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import secrets
import shutil
import socketserver
import sqlite3
import ssl
import sys
import threading
import time
import traceback
import urllib.parse

from . import VERSION
from . import portal_ui as ui
from .hub import SHA_RE, catalog_ids, check_catalog, check_files, check_open, check_tweaks, read_timeline, read_transcript

CONFIG_FILE = os.environ.get("STUDIO_HUB_CONFIG", "/etc/studio-hub/hub.json")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
REV_RE = re.compile(r"^[0-9a-f]{40}$")
TARGETS = ("linux", "windows")

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects (
  sha256 TEXT PRIMARY KEY, bytes INTEGER NOT NULL, by TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS builds (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game TEXT NOT NULL, revision TEXT NOT NULL, target TEXT NOT NULL,
  object TEXT NOT NULL REFERENCES objects(sha256), object_bytes INTEGER NOT NULL,
  exe TEXT NOT NULL, exe_sha256 TEXT, bytes INTEGER,
  owner TEXT NOT NULL, cell TEXT NOT NULL, job TEXT,
  project_id INTEGER, mr_iid INTEGER, mr_title TEXT, mr_url TEXT, mr_state TEXT,
  gates TEXT NOT NULL, at TEXT NOT NULL, expires TEXT,
  UNIQUE (game, revision, target, cell));
CREATE INDEX IF NOT EXISTS builds_mr ON builds (game, mr_iid);
-- A play session. What it played is copied in, so the record outlives the build's expiry.
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, build INTEGER NOT NULL, game TEXT NOT NULL, revision TEXT NOT NULL,
  object TEXT NOT NULL, exe TEXT NOT NULL, cell TEXT NOT NULL, project_id INTEGER, mr_iid INTEGER,
  person TEXT NOT NULL, slot INTEGER NOT NULL,
  state TEXT NOT NULL,             -- requested, starting, live, ended
  at TEXT NOT NULL, live_at TEXT, ended_at TEXT, end_reason TEXT, error TEXT,
  viewer_seconds INTEGER NOT NULL DEFAULT 0, last_viewer_at TEXT,
  reported INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sessions_state ON sessions (state);
-- A prototype: one version of a mechanic's web sketch for an issue, a single HTML file.
CREATE TABLE IF NOT EXISTS prototypes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game TEXT NOT NULL, issue INTEGER NOT NULL, version INTEGER NOT NULL,
  title TEXT NOT NULL, note TEXT, revision TEXT NOT NULL,
  object TEXT NOT NULL REFERENCES objects(sha256), bytes INTEGER NOT NULL,
  owner TEXT NOT NULL, cell TEXT NOT NULL, job TEXT, issue_url TEXT, at TEXT NOT NULL,
  UNIQUE (game, issue, version));
"""
# Columns added after the first schema, added in place to a depot.db that predates them.
#   builds.catalog         the build's Stage catalogue (JSON), from its manifest
#   sessions.open_target   what the session opened: game, stage or stage:<id>
#   sessions.tweaks        the numbers tuned on the Stage (JSON), collected by the Forge at the end
#   sessions.collected     1 once the Forge has collected the session's tweaks (or found none)
#   sessions.recording, .log, .timeline   the session's files in the depot (objects), from the Forge
#   sessions.recording_seconds, .recording_start   the recording's length, and when it began (epoch)
#   sessions.files_at      when the Forge named the files; .files_note: why there's no recording
COLUMNS = {"builds": [("catalog", "TEXT")],
           # which vendor, model and effort wrote a prototype's version, as its cell says
           "prototypes": [("made_with", "TEXT")],
           "sessions": [("open_target", "TEXT"), ("tweaks", "TEXT"), ("collected", "INTEGER NOT NULL DEFAULT 0"),
                        ("recording", "TEXT"), ("log", "TEXT"), ("timeline", "TEXT"),
                        ("recording_seconds", "REAL"), ("recording_start", "REAL"),
                        ("files_at", "TEXT"), ("files_note", "TEXT"),
                        # the player's voice, when they turned their microphone on: its own file
                        # (Ogg Opus), and when it began (epoch); the recording's sound has it mixed in
                        ("voice", "TEXT"), ("voice_start", "REAL"),
                        # what the voice says, written on the Forge by a local speech model (JSON
                        # lines on the voice file's clock); it arrives after the other files
                        ("transcript", "TEXT")]}
SESSION_FILES = ("recording", "log", "timeline", "voice", "transcript")
ACTIVE = ("requested", "starting", "live")
COLLECT_WAIT = dt.timedelta(seconds=120)   # a play is reported without its tweaks after this
PLAYED_DAYS, PLAYED_MAX = 7, 30            # what /v1/played lists: a person's sessions of the last days


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.isoformat(timespec="seconds")


def log(msg):
    print(msg, flush=True)


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


class Forbidden(Exception):
    pass


class BadRequest(Exception):
    pass


# --- the depot ---------------------------------------------------------------------------------

class Depot:
    def __init__(self, cfg):
        self.root = cfg["depot"]
        self.build_days = int(cfg.get("build_days", 30))
        self.max_bytes = int(cfg.get("max_object_bytes", 4 << 30))
        self.session_days = int(cfg.get("session_days", 30))
        self.max_session_bytes = int(cfg.get("max_session_file_bytes", 3 << 30))
        self.prototype_days = int(cfg.get("prototype_days", 90))
        self.max_prototype_bytes = int(cfg.get("max_prototype_bytes", 15 << 20))
        for d in ("objects", "tmp"):
            os.makedirs(os.path.join(self.root, d), mode=0o750, exist_ok=True)
        self.db_path = os.path.join(self.root, "depot.db")
        with self.db() as db:
            db.executescript(SCHEMA)
            for table, cols in COLUMNS.items():
                have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
                for name, decl in cols:
                    if name not in have:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                        log(f"depot: added {table}.{name}")

    def db(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def path(self, sha):
        return os.path.join(self.root, "objects", sha[:2], sha)

    def has(self, sha):
        return os.path.isfile(self.path(sha))

    def receive(self, sha, rfile, length, by, limit=None):
        """Stream length bytes into the depot as object sha; refuse if the hash differs."""
        limit = self.max_bytes if limit is None else limit
        if length > limit:
            raise BadRequest(f"object larger than {limit} bytes")
        if self.has(sha):
            # Drain the body so the client sees a clean answer.
            while length > 0:
                chunk = rfile.read(min(length, 1 << 20))
                if not chunk:
                    break
                length -= len(chunk)
            return False
        tmp = os.path.join(self.root, "tmp", f"{sha}.{threading.get_ident()}")
        h, left = hashlib.sha256(), length
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise BadRequest("upload ended early")
                    h.update(chunk)
                    f.write(chunk)
                    left -= len(chunk)
            if h.hexdigest() != sha:
                raise BadRequest(f"content hashes to {h.hexdigest()}, not {sha}")
            os.makedirs(os.path.dirname(self.path(sha)), mode=0o750, exist_ok=True)
            os.chmod(tmp, 0o440)
            os.replace(tmp, self.path(sha))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO objects VALUES (?, ?, ?, ?)", (sha, length, by, iso(now())))
        return True

    def add_build(self, m, cell, owner):
        """A build manifest from a cell. The owner and cell come from the certificate."""
        for k in ("game", "revision", "target", "object", "exe", "gates"):
            if k not in m:
                raise BadRequest(f"manifest needs {k}")
        if not NAME_RE.match(str(m["game"])) or not REV_RE.match(str(m["revision"])):
            raise BadRequest("bad game or revision")
        if m["target"] not in TARGETS or not SHA_RE.match(str(m["object"])):
            raise BadRequest("bad target or object")
        exe = os.path.normpath(str(m["exe"]))
        if exe.startswith(("/", "..")) or "\0" in exe:
            raise BadRequest("exe must be a path inside the build")
        gates = m["gates"]
        if not isinstance(gates, dict) or not gates.get("passed"):
            raise BadRequest("the depot takes builds from passing gates only")
        if not self.has(m["object"]):
            raise BadRequest("upload the object first")
        mr = m.get("mr") or {}
        # The portal draws its pages from these: an MR's number and a build's size are numbers,
        # whatever a manifest says.
        if not isinstance(mr, dict) or (mr and not (_whole(mr.get("iid")) and 0 < mr["iid"] < 10 ** 9)):
            raise BadRequest("mr.iid is the MR's number")
        if m.get("bytes") is not None and not (_whole(m["bytes"]) and 0 <= m["bytes"] < 10 ** 15):
            raise BadRequest("bytes is the build's size")
        # The Stage catalogue is the game's own data, so the hub checks it again. A bad one costs
        # the build its Stage buttons, not its place in the depot.
        catalog = check_catalog(m["catalog"]) if m.get("catalog") is not None else None
        if m.get("catalog") is not None and not catalog:
            log(f"depot: {m['game']}@{str(m['revision'])[:10]} from {cell}: its Stage catalogue isn't one; ignored")
        expires = iso(now() + dt.timedelta(days=self.build_days))
        size = os.path.getsize(self.path(m["object"]))
        with self.db() as db:
            db.execute(
                """INSERT INTO builds (game, revision, target, object, object_bytes, exe, exe_sha256, bytes,
                     owner, cell, job, project_id, mr_iid, mr_title, mr_url, mr_state, gates, at, expires, catalog)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT (game, revision, target, cell) DO UPDATE SET
                     object=excluded.object, object_bytes=excluded.object_bytes, exe=excluded.exe,
                     exe_sha256=excluded.exe_sha256, bytes=excluded.bytes, job=excluded.job,
                     project_id=excluded.project_id, mr_iid=excluded.mr_iid, mr_title=excluded.mr_title,
                     mr_url=excluded.mr_url, mr_state=excluded.mr_state, gates=excluded.gates,
                     at=excluded.at, expires=excluded.expires, catalog=excluded.catalog""",
                (m["game"], m["revision"], m["target"], m["object"], size, exe, m.get("exe_sha256"),
                 m.get("bytes"), owner, cell, m.get("job"), mr.get("project_id"), mr.get("iid"),
                 mr.get("title"), mr.get("url"), mr.get("state"), json.dumps(gates), iso(now()), expires,
                 json.dumps(catalog) if catalog else None))
            row = db.execute("SELECT id FROM builds WHERE game=? AND revision=? AND target=? AND cell=?",
                             (m["game"], m["revision"], m["target"], cell)).fetchone()
        return row["id"]

    def add_prototype(self, m, cell, owner):
        """A prototype's manifest from a cell: the next version for its issue. The owner and
        cell come from the certificate. Posting the same file for the same revision again
        gives the version it already has."""
        for k in ("game", "issue", "revision", "object", "title"):
            if k not in m:
                raise BadRequest(f"manifest needs {k}")
        if not NAME_RE.match(str(m["game"])) or not REV_RE.match(str(m["revision"])):
            raise BadRequest("bad game or revision")
        issue = m["issue"]
        if not isinstance(issue, int) or isinstance(issue, bool) or not 0 < issue < 10 ** 9:
            raise BadRequest("issue is the issue's number")
        if not SHA_RE.match(str(m["object"])):
            raise BadRequest("bad object")
        if not self.has(m["object"]):
            raise BadRequest("upload the object first")
        size = os.path.getsize(self.path(m["object"]))
        if size > self.max_prototype_bytes:
            raise BadRequest(f"a prototype is one file of at most {self.max_prototype_bytes} bytes")
        title, note, url = m["title"], m.get("note"), m.get("issue_url")
        if not isinstance(title, str) or not title.strip():
            raise BadRequest("title is text")
        title = " ".join("".join(c if c.isprintable() else " " for c in title).split())[:200]
        note = note[:4000] if isinstance(note, str) and note.strip() else None
        made = m.get("made_with")
        made = " ".join("".join(c if c.isprintable() else " " for c in made).split())[:120] if isinstance(made, str) else None
        url = url if isinstance(url, str) and re.fullmatch(r"https://[^\s\"'<>]{1,300}", url) else None
        with self.db() as db:
            same = db.execute("SELECT version FROM prototypes WHERE game=? AND issue=? AND revision=? AND object=?",
                              (m["game"], issue, m["revision"], m["object"])).fetchone()
            if same:
                return same["version"]
            v = db.execute("SELECT COALESCE(MAX(version), 0) + 1 AS v FROM prototypes WHERE game=? AND issue=?",
                           (m["game"], issue)).fetchone()["v"]
            db.execute("INSERT INTO prototypes (game, issue, version, title, note, revision, object, bytes, owner, "
                       "cell, job, issue_url, at, made_with) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (m["game"], issue, v, title, note, m["revision"], m["object"], size, owner, cell,
                        str(m["job"])[:80] if m.get("job") else None, url, iso(now()), made or None))
        return v

    def mr_state(self, m, cell):
        """A cell reports an MR's state (opened, merged, closed) for the builds it uploaded."""
        if not NAME_RE.match(str(m.get("game", ""))) or not isinstance(m.get("iid"), int):
            raise BadRequest("needs game and iid")
        if m.get("state") not in ("opened", "merged", "closed", "locked"):
            raise BadRequest("bad state")
        with self.db() as db:
            n = db.execute("UPDATE builds SET mr_state=?, mr_title=COALESCE(?, mr_title) "
                           "WHERE game=? AND mr_iid=? AND cell=?",
                           (m["state"], m.get("title"), m["game"], m["iid"], cell)).rowcount
        return n

    def gc(self):
        """Expired builds go, and sessions older than session_days let go of their files; then
        objects no build and no session refers to (an hour's grace for an upload whose manifest
        or sync is on its way); then stale temporary files."""
        t = now()
        with self.db() as db:
            gone = db.execute("DELETE FROM builds WHERE expires IS NOT NULL AND expires < ?", (iso(t),)).rowcount
            old = db.execute(
                "UPDATE sessions SET recording=NULL, log=NULL, timeline=NULL, voice=NULL, transcript=NULL WHERE ended_at < ? "
                "AND (recording IS NOT NULL OR log IS NOT NULL OR timeline IS NOT NULL OR voice IS NOT NULL "
                "OR transcript IS NOT NULL)",
                (iso(t - dt.timedelta(days=self.session_days)),)).rowcount
            if old:
                log(f"gc: {old} session(s) past {self.session_days} days let go of their files")
            # A prototype goes, every version of it, once its newest is older than prototype_days.
            protos = db.execute(
                "DELETE FROM prototypes WHERE (game, issue) IN "
                "(SELECT game, issue FROM prototypes GROUP BY game, issue HAVING MAX(at) < ?)",
                (iso(t - dt.timedelta(days=self.prototype_days)),)).rowcount
            if protos:
                log(f"gc: {protos} prototype version(s) past {self.prototype_days} days removed")
            orphans = [r["sha256"] for r in db.execute(
                "SELECT sha256 FROM objects WHERE at < ? AND sha256 NOT IN (SELECT object FROM builds) "
                "AND sha256 NOT IN (SELECT object FROM prototypes) "
                + "".join(f"AND sha256 NOT IN (SELECT {c} FROM sessions WHERE {c} IS NOT NULL) " for c in SESSION_FILES),
                (iso(t - dt.timedelta(hours=1)),))]
            for sha in orphans:
                try:
                    os.unlink(self.path(sha))
                except FileNotFoundError:
                    pass
                db.execute("DELETE FROM objects WHERE sha256=?", (sha,))
        tmpdir = os.path.join(self.root, "tmp")
        for fn in os.listdir(tmpdir):
            p = os.path.join(tmpdir, fn)
            if time.time() - os.path.getmtime(p) > 86400:
                os.unlink(p)
        if gone or orphans:
            log(f"gc: {gone} expired build(s), {len(orphans)} object(s) removed")


# --- the broker: play sessions on the Forge ------------------------------------------------------

class Broker:
    def __init__(self, cfg, depot):
        self.depot = depot
        self.slots = int(cfg.get("slots", 4))
        self.idle = dt.timedelta(minutes=int(cfg.get("idle_minutes", 10)))
        self.cap = dt.timedelta(hours=float(cfg.get("cap_hours", 2)))
        self.start_limit = dt.timedelta(minutes=int(cfg.get("start_minutes", 5)))
        self.play_min = int(cfg.get("play_min_seconds", 30))
        self.lock = threading.Lock()          # slot choice and state changes, one at a time
        self.last_sync = None

    def session(self, sid):
        with self.depot.db() as db:
            return db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()

    def active(self):
        with self.depot.db() as db:
            return db.execute(f"SELECT * FROM sessions WHERE state IN {ACTIVE} ORDER BY slot").fetchall()

    def request(self, build_id, person, open_target="game"):
        """A person presses Play (open_target game) or opens the build's Stage (stage, or
        stage:<id> for one asset). Their session on this build opened the same way if they have
        one; otherwise a new one on a free slot, ending their other session (on another build,
        or this build opened another way). None: all busy."""
        with self.lock, self.depot.db() as db:
            b = db.execute("SELECT * FROM builds WHERE id=?", (build_id,)).fetchone()
            if not b or b["target"] != "linux":
                raise BadRequest("no such Linux build")
            catalog = json.loads(b["catalog"]) if b["catalog"] else None
            target = check_open(open_target, catalog or {"assets": []})
            if not target or (target != "game" and not catalog_ids(catalog)):
                raise BadRequest(f"this build can't open {str(open_target)[:60]!r}")
            mine = db.execute(f"SELECT * FROM sessions WHERE person=? AND state IN {ACTIVE}", (person,)).fetchall()
            for s in mine:
                if s["build"] == build_id and (s["open_target"] or "game") == target:
                    return s["id"]
            for s in mine:
                self._end(db, s["id"], f"reopened on {target}" if s["build"] == build_id else "replaced by another build")
            used = {r["slot"] for r in db.execute(f"SELECT slot FROM sessions WHERE state IN {ACTIVE}")}
            free = [n for n in range(self.slots) if n not in used]
            if not free:
                return None
            sid = secrets.token_hex(8)
            db.execute("INSERT INTO sessions (id, build, game, revision, object, exe, cell, project_id, mr_iid, "
                       "person, slot, state, at, open_target) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (sid, b["id"], b["game"], b["revision"], b["object"], b["exe"], b["cell"], b["project_id"],
                        b["mr_iid"], person, free[0], "requested", iso(now()), target))
        log(f"broker: {sid} {b['game']}@{b['revision'][:10]} ({target}) for {person} on slot {free[0]}")
        return sid

    @staticmethod
    def _end(db, sid, reason, error=None):
        db.execute(f"UPDATE sessions SET state='ended', ended_at=?, end_reason=?, error=? "
                   f"WHERE id=? AND state IN {ACTIVE}", (iso(now()), reason, error, sid))
        log(f"broker: {sid} ended ({reason}{': ' + error if error else ''})")

    def end(self, sid, person, reason="ended by its person"):
        with self.lock, self.depot.db() as db:
            s = db.execute("SELECT person FROM sessions WHERE id=?", (sid,)).fetchone()
            if not s or s["person"] != person:
                raise Forbidden("not your session")
            self._end(db, sid, reason)

    def sweep(self, db=None):
        """End sessions past their limits: never started, idle, or at the cap."""
        t = now()
        own = db is None
        db = db or self.depot.db()
        try:
            for s in db.execute(f"SELECT * FROM sessions WHERE state IN {ACTIVE}").fetchall():
                at = dt.datetime.fromisoformat(s["at"])
                if s["state"] != "live" and t - at > self.start_limit:
                    self._end(db, s["id"], "didn't start")
                elif s["state"] == "live":
                    seen = max(dt.datetime.fromisoformat(s["live_at"]),
                               dt.datetime.fromisoformat(s["last_viewer_at"]) if s["last_viewer_at"] else at)
                    if t - seen > self.idle:
                        self._end(db, s["id"], f"no viewer for {int(self.idle.total_seconds() // 60)} minutes")
                    elif t - at > self.cap:
                        self._end(db, s["id"], f"the {self.cap.total_seconds() / 3600:g}-hour cap")
            if own:
                db.commit()
        finally:
            if own:
                db.close()

    def sync(self, report):
        """The Forge says what runs (ready or not, viewers) and what failed; the hub answers with
        the sessions that should run. Anything not in the answer, the Forge removes."""
        running = report.get("running") or {}
        failed = report.get("failed") or {}
        collected = report.get("collected") or {}
        files = report.get("files") or {}
        if not all(isinstance(x, dict) for x in (running, failed, collected, files)):
            raise BadRequest("running, failed, collected and files are objects")
        t = now()
        step = min((t - self.last_sync).total_seconds(), 10) if self.last_sync else 0
        self.last_sync = t
        with self.lock, self.depot.db() as db:
            for sid, msg in failed.items():
                self._end(db, str(sid), "failed on the Forge", str(msg)[:2000])
            # The Forge collects a session's tweaks.json as it removes the container, which it
            # does only once the session has ended here. Null: there were none, or the container
            # was gone. Anything that isn't tweaks is dropped, never stored.
            for sid, raw in collected.items():
                s = db.execute("SELECT state, game FROM sessions WHERE id=?", (str(sid),)).fetchone()
                if not s or s["state"] in ACTIVE:
                    continue
                tw = check_tweaks(raw) if raw is not None else None
                if raw is not None and tw is None:
                    log(f"broker: {sid}: the Forge's tweaks for it aren't tweaks; dropped")
                db.execute("UPDATE sessions SET tweaks=?, collected=1 WHERE id=?",
                           (json.dumps(tw) if tw and tw["assets"] else None, str(sid)))
            # A session's files, named once, after it ended: the recording, the player log and
            # the timeline, each an object the Forge has already uploaded. One that isn't in the
            # depot is dropped from the record, never trusted.
            for sid, raw in files.items():
                s = db.execute("SELECT state, files_at, voice, transcript FROM sessions WHERE id=?",
                               (str(sid),)).fetchone()
                if not s or s["state"] in ACTIVE:
                    continue
                f = check_files(raw)
                if f is None:
                    log(f"broker: {sid}: the Forge's files for it aren't a files report; dropped")
                    continue
                if s["files_at"]:
                    # The one thing that may follow: the voice's transcript, which takes the
                    # Forge a while to write. Once, and only for a session that has a voice.
                    if f["transcript"] and s["voice"] and not s["transcript"] and self.depot.has(f["transcript"]):
                        db.execute("UPDATE sessions SET transcript=? WHERE id=?", (f["transcript"], str(sid)))
                        log(f"broker: {sid} files: transcript")
                    continue
                for k in SESSION_FILES:
                    if f[k] and not self.depot.has(f[k]):
                        log(f"broker: {sid}: its {k} {f[k][:12]} isn't in the depot; dropped")
                        f[k] = None
                db.execute("UPDATE sessions SET recording=?, log=?, timeline=?, recording_seconds=?, "
                           "recording_start=?, files_note=?, files_at=?, voice=?, voice_start=?, transcript=? "
                           "WHERE id=?",
                           (f["recording"], f["log"], f["timeline"], f["recording_seconds"] if f["recording"] else None,
                            f["recording_start"] if f["recording"] else None, f["note"], iso(t),
                            f["voice"], f["voice_start"] if f["voice"] else None,
                            f["transcript"] if f["voice"] else None, str(sid)))
                log(f"broker: {sid} files: " + (", ".join(k for k in SESSION_FILES if f[k]) or "none")
                    + (f" ({f['note']})" if f["note"] else ""))
            for sid, st in running.items():
                s = db.execute("SELECT * FROM sessions WHERE id=?", (str(sid),)).fetchone()
                if not s or s["state"] not in ACTIVE:
                    continue
                if st.get("ready") and s["state"] != "live":
                    db.execute("UPDATE sessions SET state='live', live_at=? WHERE id=?", (iso(t), s["id"]))
                    log(f"broker: {s['id']} live on slot {s['slot']}")
                elif s["state"] == "requested":
                    db.execute("UPDATE sessions SET state='starting' WHERE id=?", (s["id"],))
                if int(st.get("viewers") or 0) > 0:
                    db.execute("UPDATE sessions SET viewer_seconds = viewer_seconds + ?, last_viewer_at=? WHERE id=?",
                               (int(step), iso(t), s["id"]))
            self.sweep(db)
            rows = db.execute(f"SELECT * FROM sessions WHERE state IN {ACTIVE} ORDER BY slot").fetchall()
        return {"sessions": [{"id": s["id"], "slot": s["slot"], "object": s["object"], "exe": s["exe"],
                              "game": s["game"], "revision": s["revision"], "open": s["open_target"] or "game"}
                             for s in rows]}

    def stream_ok(self, slot, person):
        with self.depot.db() as db:
            s = db.execute("SELECT person FROM sessions WHERE slot=? AND state='live'", (slot,)).fetchone()
        return bool(s) and s["person"] == person

    def plays(self, cell):
        """Ended sessions of this cell's builds that someone watched, not yet reported: once the
        Forge has collected their tweaks, or COLLECT_WAIT after the end if it hasn't (a Forge
        that's down mustn't hold play evidence back for good)."""
        cutoff = iso(now() - COLLECT_WAIT)
        with self.depot.db() as db:
            rows = db.execute("SELECT s.*, b.catalog AS build_catalog FROM sessions s LEFT JOIN builds b ON b.id = s.build "
                              "WHERE s.cell=? AND s.state='ended' AND s.reported=0 AND s.viewer_seconds >= ? "
                              "AND (s.collected=1 OR s.ended_at <= ?)", (cell, self.play_min, cutoff)).fetchall()
        out = []
        for s in rows:
            p = {k: s[k] for k in ("id", "game", "revision", "project_id", "mr_iid", "person", "viewer_seconds",
                                   "at", "ended_at", "end_reason")}
            p["open"] = s["open_target"] or "game"
            p["tweaks"] = json.loads(s["tweaks"]) if s["tweaks"] else None
            if p["open"].startswith("stage:") and s["build_catalog"]:
                names = {a["id"]: a["name"] for a in json.loads(s["build_catalog"]).get("assets", [])}
                p["open_name"] = names.get(p["open"][6:])
            out.append(p)
        return out

    def sessions_of(self, cell, game, mr=None):
        """Ended sessions of this cell's builds of a game that someone watched, newest first,
        with their files: what `studio watch` lists. Whoever played them, the build is the
        cell's, so its agents may look."""
        sql = "SELECT * FROM sessions WHERE cell=? AND game=? AND state='ended' AND viewer_seconds > 0"
        args = [cell, game]
        if mr is not None:
            sql += " AND mr_iid=?"
            args.append(mr)
        with self.depot.db() as db:
            rows = db.execute(sql + " ORDER BY at DESC LIMIT 50", args).fetchall()
        return [self.session_row(s) for s in rows]

    @staticmethod
    def session_row(s):
        """An ended session with its files, as a cell is told of it."""
        p = {k: s[k] for k in ("id", "game", "revision", "project_id", "mr_iid", "person", "viewer_seconds", "at",
                               "ended_at", "end_reason", "recording", "recording_seconds", "recording_start",
                               "log", "timeline", "voice", "voice_start", "transcript")}
        p["open"] = s["open_target"] or "game"
        p["tweaks"] = json.loads(s["tweaks"]) if s["tweaks"] else None
        p["note"] = s["files_note"]
        return p

    def played_by(self, person):
        """The sessions this person played and watched in the last days, newest first, with
        their files and whose build each was: what the person's own desk drafts a playtest
        note from. Whichever cell built it, they saw and said all of it themselves."""
        since = iso(now() - dt.timedelta(days=PLAYED_DAYS))
        with self.depot.db() as db:
            rows = db.execute("SELECT s.*, b.catalog AS build_catalog FROM sessions s LEFT JOIN builds b ON b.id = s.build "
                              "WHERE s.person=? AND s.state='ended' AND s.viewer_seconds > 0 "
                              "AND s.at >= ? ORDER BY s.at DESC LIMIT ?", (person, since, PLAYED_MAX)).fetchall()
        return [dict(self.session_row(s), cell=s["cell"], stage=self.stage_of(s["build_catalog"])) for s in rows]

    @staticmethod
    def stage_of(catalog):
        """The build's Stage assets, [{"id", "name"}], from its checked catalogue; [] without one."""
        try:
            assets = json.loads(catalog).get("assets", []) if catalog else []
        except (ValueError, AttributeError):
            return []
        return [{"id": a["id"], "name": a["name"]} for a in assets if isinstance(a, dict) and "id" in a and "name" in a]

    def session_file_of(self, cell, sha, person=None):
        """Is this object a file of a session of one of the cell's builds, or (given the cell's
        person) of a session that person played?"""
        whose, args = "cell=?", [cell]
        if person:
            whose, args = "(cell=? OR person=?)", [cell, person]
        with self.depot.db() as db:
            return bool(db.execute(f"SELECT 1 FROM sessions WHERE {whose} AND (recording=? OR log=? OR timeline=? OR "
                                   "voice=? OR transcript=?) LIMIT 1", (*args, sha, sha, sha, sha, sha)).fetchone())

    def reported(self, sid, cell):
        with self.depot.db() as db:
            n = db.execute("UPDATE sessions SET reported=1 WHERE id=? AND cell=?", (sid, cell)).rowcount
        if not n:
            raise BadRequest("no such play of yours")


# --- :8443, cells and the Forge ------------------------------------------------------------------

class ApiHandler(http.server.BaseHTTPRequestHandler):
    server_version = f"studio-hubd/{VERSION}"

    def log_message(self, fmt, *args):
        log(f"api {getattr(self, 'who', '?')} {fmt % args}")

    def log_request(self, code="-", size="-"):
        # The Forge syncs every 2 s. The broker logs what a sync changes (live, ended, failed);
        # a sync that went through is not news. Refused or failed syncs are still logged.
        if self.path == "/v1/forge/sync" and code == 200:
            return
        super().log_request(code, size)

    def identity(self):
        cert = self.connection.getpeercert() or {}
        cn = None
        for rdn in cert.get("subject", ()):
            for k, v in rdn:
                if k == "commonName":
                    cn = v
        c = self.server.cfg["clients"].get(cn or "")
        if not c or c["ip"] != self.client_address[0]:
            raise Forbidden(f"{cn} from {self.client_address[0]} isn't a studio client")
        self.who = cn
        heard = getattr(self.server, "heard", None)
        if heard is not None:
            heard[cn] = now()                # the portal shows who the hub last heard from
        return cn, c

    def reply(self, code, obj=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def run(self, fn):
        try:
            fn(*self.identity())
        except Forbidden as e:
            self.reply(403, {"error": str(e)})
        except BadRequest as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            log("api error:\n" + traceback.format_exc())
            self.reply(500, {"error": str(e)[:300]})

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1 << 20:
            raise BadRequest("request too large")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise BadRequest("bad JSON") from None

    def object_sha(self):
        m = re.fullmatch(r"/v1/objects/([0-9a-f]{64})", self.path)
        if not m:
            raise BadRequest("no such object path")
        return m.group(1)

    def do_GET(self):
        def go(cn, c):
            depot = self.server.depot
            if self.path == "/v1/whoami":
                return self.reply(200, {"name": cn, **{k: v for k, v in c.items() if k != "ip"}})
            if self.path == "/v1/plays":
                if c["kind"] != "cell":
                    raise Forbidden("plays are reported to the cells that uploaded the builds")
                return self.reply(200, self.server.broker.plays(cn))
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/v1/sessions":
                if c["kind"] != "cell":
                    raise Forbidden("sessions are listed for the cells that uploaded the builds")
                q = urllib.parse.parse_qs(u.query, max_num_fields=4)
                game, mr = (q.get("game") or [""])[0], (q.get("mr") or [None])[0]
                if not NAME_RE.match(game) or (mr is not None and not mr.isdigit()):
                    raise BadRequest("needs game, and mr as a number if given")
                return self.reply(200, self.server.broker.sessions_of(cn, game, int(mr) if mr is not None else None))
            if u.path == "/v1/played":
                if c["kind"] != "cell" or not c.get("owner"):
                    raise Forbidden("the sessions a person played are listed for that person's cell")
                return self.reply(200, self.server.broker.played_by(c["owner"]))
            sha = self.object_sha()
            # The Forge downloads builds. A cell downloads only the files of sessions of its own
            # builds, and of sessions its own person played.
            if c["kind"] != "forge" and not (c["kind"] == "cell"
                                             and self.server.broker.session_file_of(cn, sha, c.get("owner"))):
                raise Forbidden("only the Forge downloads objects, and a cell the files of its own builds' sessions "
                                "and of the sessions its person played")
            if not depot.has(sha):
                return self.reply(404, {"error": "no such object"})
            p = depot.path(sha)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.path.getsize(p)))
            self.end_headers()
            with open(p, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
        self.run(go)

    def do_HEAD(self):
        def go(cn, c):
            self.reply(200 if self.server.depot.has(self.object_sha()) else 404)
        self.run(go)

    def do_PUT(self):
        def go(cn, c):
            # Cells upload builds; the Forge uploads sessions' files, to its own smaller limit.
            if c["kind"] not in ("cell", "forge"):
                raise Forbidden("only cells and the Forge upload")
            depot = self.server.depot
            sha = self.object_sha()
            if "Content-Length" not in self.headers:
                raise BadRequest("Content-Length required")
            new = depot.receive(sha, self.rfile, int(self.headers["Content-Length"]), cn,
                                limit=depot.max_session_bytes if c["kind"] == "forge" else None)
            log(f"depot: {sha[:12]} from {cn}" + ("" if new else " (already held)"))
            self.reply(201 if new else 200, {"object": sha})
        self.run(go)

    def do_POST(self):
        def go(cn, c):
            # The body is read before anything is answered. A connection closed with request
            # bytes still unread is reset, and the client loses the answer: until 2026-11-17 a
            # reported play was marked here and seen by its cell as "connection reset", every
            # time, because this path never read the cell's two-byte body.
            data = self.body_json()
            if self.path == "/v1/forge/sync":
                if c["kind"] != "forge":
                    raise Forbidden("only the Forge syncs sessions")
                return self.reply(200, self.server.broker.sync(data))
            if c["kind"] != "cell":
                raise Forbidden("only cells post builds and plays")
            depot = self.server.depot
            m = re.fullmatch(r"/v1/plays/([0-9a-f]{16})/reported", self.path)
            if m:
                self.server.broker.reported(m.group(1), cn)
                return self.reply(200, {"reported": m.group(1)})
            if self.path == "/v1/builds":
                m = data
                bid = depot.add_build(m, cn, c["owner"])
                url = f"{self.server.cfg['portal_url']}/g/{m['game']}/r/{m['revision']}"
                log(f"depot: build {bid} {m['game']}@{m['revision'][:10]} {m['target']} from {cn} ({c['owner']})")
                return self.reply(201, {"id": bid, "url": url})
            if self.path == "/v1/prototypes":
                v = depot.add_prototype(data, cn, c["owner"])
                url = f"{self.server.cfg['portal_url']}/p/{data['game']}/{data['issue']}"
                log(f"depot: prototype {data['game']}#{data['issue']} v{v} from {cn} ({c['owner']})")
                return self.reply(201, {"version": v, "url": url})
            if self.path == "/v1/mr-state":
                return self.reply(200, {"builds": depot.mr_state(data, cn)})
            raise BadRequest("no such path")
        self.run(go)


class TLSServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """The handshake happens in the request's own thread, so a slow client holds up no one."""
    daemon_threads = True

    def finish_request(self, request, client_address):
        request.settimeout(30)
        try:
            request = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError) as e:
            log(f"tls: {client_address[0]}: {e}")
            return
        # The TLS socket took over the connection; the server closes only the plain one it saw.
        try:
            request.settimeout(1800)
            super().finish_request(request, client_address)
        finally:
            request.close()


# --- :8080, the portal -------------------------------------------------------------------------
# What a page looks like is portal_ui's. Here: who may see what, and the rows a page is drawn from.

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portal_static")
STATIC_TYPES = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".js": "text/javascript; charset=utf-8"}
SCRIPT = "portal.js"

# A page loads the portal's own stylesheet and icon, plays the depot's recordings, and posts its
# forms back here; it runs no script and loads nothing from anywhere else.
PAGE_CSP = ("default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; media-src 'self'; "
            "form-action 'self'; base-uri 'none'")


def script_csp(origin, script, frame=None):
    """PAGE_CSP for a page that runs the portal's script: that one file, named by its whole
    address (which has its content's hash in it), and the two addresses it may read. No inline
    script, no eval, and no other file, not even from this hostname: the play streams and the
    cells' terminals share it. And Trusted Types: nothing on the page may turn text into markup
    or script, so what the script shows is elements and text or it doesn't run. frame: the one
    path this page may show in a frame (a running session's own stream), or none at all."""
    origin = origin.rstrip("/")
    return ("default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; media-src 'self'; "
            f"script-src {origin}{script}; connect-src {origin}/live.json {origin}/index.json; "
            + (f"frame-src {origin}{frame}; " if frame else "")
            + "form-action 'self'; base-uri 'none'; require-trusted-types-for 'script'; trusted-types 'none'")
# A prototype's file is code an agent wrote, so it gets the tightest answer a browser will
# honour. "sandbox" without allow-same-origin gives the page an origin of its own that matches
# nothing: no portal cookies, pages or storage; no forms, pop-ups or leaving the frame. The rest
# lets it run its own inline script and use what's inside the file, and load or call nothing.
PROTOTYPE_CSP = ("sandbox allow-scripts allow-pointer-lock; default-src 'none'; script-src 'unsafe-inline'; "
                 "style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; "
                 "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
# The page that frames it: as strict as every other page, plus a frame of the portal's own
# address. A prototype that sends its frame elsewhere is stopped here.
FRAME_PAGE_CSP = ("default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; frame-src 'self'; "
                  "form-action 'self'; base-uri 'none'")
PERSON_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
TUNE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,40}=-?[0-9.]{1,20}(,[A-Za-z_][A-Za-z0-9_]{0,40}=-?[0-9.]{1,20}){0,60}")


class Static:
    """The portal's own few files (its stylesheet, its icon, its script), read once. Each is
    served under its content's hash, so a browser may keep it for good and a new version is a
    new address."""

    def __init__(self, root=STATIC_DIR):
        self.files = {}
        for fn in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            ext = os.path.splitext(fn)[1]
            if ext in STATIC_TYPES:
                with open(os.path.join(root, fn), "rb") as f:
                    raw = f.read()
                h = hashlib.sha256(raw)
                self.files[fn] = (h.hexdigest()[:12], raw, STATIC_TYPES[ext], "sha256-" + base64.b64encode(h.digest()).decode())

    def url(self, name):
        return f"/static/{self.files[name][0] if name in self.files else '0'}/{name}"

    def get(self, tag, name):
        f = self.files.get(name)
        return f if f and f[0] == tag else None


class PortalHandler(http.server.BaseHTTPRequestHandler):
    server_version = f"studio-hubd/{VERSION}"

    def log_message(self, fmt, *args):
        log(f"portal {getattr(self, 'person', '-')} {fmt % args}")

    def log_request(self, code="-", size="-"):
        # Traefik asks before every request to a slot. Who watched which session is in the
        # sessions table; the journal keeps only the refusals. The portal's own files aren't news,
        # nor is a page asking, every few seconds, whether anything changed.
        if code == 200 and (self.path in ("/auth/stream", "/live.json") or self.path.startswith("/static/")):
            return
        super().log_request(code, size)

    def send(self, code, body, ctype="text/html; charset=utf-8", csp=None):
        raw = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", csp or PAGE_CSP)
        self.end_headers()
        self.wfile.write(raw)

    def heard(self):
        """The Forge, then the cells: (name, kind, owner, seconds since each last spoke to the
        hub), None for one that hasn't since the hub started."""
        heard, t = self.server.heard, now()
        clients = sorted(self.server.cfg["clients"].items(), key=lambda c: (c[1].get("kind") != "forge", c[0]))
        return [(cn, c.get("kind"), c.get("owner"), (t - heard[cn]).total_seconds() if cn in heard else None)
                for cn, c in clients]

    def shell(self, query=""):
        d, b = self.server.depot, self.server.broker
        return ui.Shell(self.person, urllib.parse.urlsplit(self.path).path, self.server.static.url, b.slots, b.active(),
                        self.person in self.cell_owners(), self.heard(), VERSION,
                        {"build": d.build_days, "session": d.session_days, "prototype": d.prototype_days}, query)

    def page(self, title, body, code=200, head="", csp=None, sh=None, live="", stream=None):
        """A page in the frame. It runs the portal's script unless it's given a policy of its own
        (the page that frames a prototype has one, and runs none). live "auto": the script may
        reload this page by itself when the studio changes. stream: a running session's stream,
        which this page alone may show in a frame; it then fills the window under its own bar."""
        sh = sh or self.shell()
        static = self.server.static
        if csp is None and SCRIPT in static.files:
            sh.script, sh.stamp, sh.live = (static.url(SCRIPT), static.files[SCRIPT][3]), self.stamp(), live
            csp = script_csp(self.server.cfg["portal_url"], static.url(SCRIPT), stream)
        elif csp is None and stream:
            csp = PAGE_CSP + f"; frame-src {self.server.cfg['portal_url'].rstrip('/')}{stream}"
        self.send(code, sh.page(title if title == "Studio" else f"{title} · Studio", body, head,
                                cls="player" if stream else "", bare=bool(stream)), csp=csp)

    def json(self, obj):
        self.send(200, json.dumps(obj), "application/json", csp="default-src 'none'")

    def missing(self, title, text=""):
        return self.page("Not found", ui.oops(title, text), 404)

    def broke(self):
        """Something failed while a page was drawn: say so, even if the frame can't be drawn either."""
        log("portal error:\n" + traceback.format_exc())
        try:
            self.page("Error", ui.oops("Something broke", "It's in the hub's journal.", 500), 500)
        except Exception:  # noqa: BLE001
            self.send(500, "Something broke. It's in the hub's journal.\n", "text/plain; charset=utf-8")

    def redirect(self, where):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def who(self):
        """The person, or None after answering: only Traefik, after Authentik, says who."""
        self.person = None
        if self.client_address[0] not in self.server.cfg["portal_proxies"]:
            self.send(403, "forbidden\n", "text/plain")
            return None
        self.person = self.headers.get("X-authentik-username")
        if not self.person:
            self.send(401, "no person\n", "text/plain")
        return self.person

    def query(self):
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True, max_num_fields=8)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/healthz":
            return self.send(200, "ok\n", "text/plain")
        if not self.who():
            return None
        try:
            if path == "/auth/stream":
                return self.stream_auth()
            if path == "/auth/term":
                return self.term_auth()
            m = re.fullmatch(r"/static/([0-9a-f]{1,12})/([a-z][a-z0-9.-]{0,40})", path)
            if m:
                return self.static_file(m.group(1), m.group(2))
            if path == "/":
                return self.home()
            if path == "/live.json":
                return self.live_json()
            if path == "/index.json":
                return self.index_json()
            if path in ("/games", "/sessions", "/prototypes", "/activity", "/search"):
                return getattr(self, path[1:] + "_page")()
            m = re.fullmatch(r"/g/([a-z0-9-]+)", path)
            if m:
                return self.game_page(m.group(1))
            m = re.fullmatch(r"/g/([a-z0-9-]+)/(mr|r)/([0-9a-f]{40}|\d+)", path)
            if m and m.group(2) == "mr" and m.group(3).isdigit():
                return self.mr(m.group(1), int(m.group(3)))
            if m and m.group(2) == "r" and REV_RE.match(m.group(3)):
                return self.revision(m.group(1), m.group(3))
            m = re.fullmatch(r"/s/([0-9a-f]{16})", path)
            if m:
                return self.session_page(m.group(1))
            m = re.fullmatch(r"/p/([a-z0-9-]+)/(\d{1,9})(/v(\d{1,6})/frame)?", path)
            if m and m.group(3):
                return self.prototype_file(m.group(1), int(m.group(2)), int(m.group(4)))
            if m:
                return self.prototype_page(m.group(1), int(m.group(2)))
            m = re.fullmatch(r"/s/([0-9a-f]{16})/(recording\.mp4|player\.log|voice\.ogg)", path)
            if m:
                return self.session_file(m.group(1), m.group(2))
            self.missing("Not found")
        except (BrokenPipeError, ConnectionResetError):
            pass                                # a player that stopped loading: not an error
        except Exception:  # noqa: BLE001
            self.broke()

    def static_file(self, tag, name):
        f = self.server.static.get(tag, name)
        if not f:
            return self.missing("No such file")
        self.send_response(200)
        self.send_header("Content-Type", f[2])
        self.send_header("Content-Length", str(len(f[1])))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(f[1])
        return None

    def session_file(self, sid, name):
        """An ended session's recording or player log, for anyone on the portal. The recording
        answers byte ranges, which is how a browser seeks."""
        s = self.server.broker.session(sid)
        col, ctype = {"recording.mp4": ("recording", "video/mp4"), "voice.ogg": ("voice", "audio/ogg"),
                      "player.log": ("log", "text/plain; charset=utf-8")}[name]
        sha = s[col] if s and s["state"] not in ACTIVE else None
        if not sha or not self.server.depot.has(sha):
            return self.missing("No such file")
        p = self.server.depot.path(sha)
        total = os.path.getsize(p)
        start, end, code = 0, total - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2)) if m.group(2) else total - 1, total - 1)
            else:
                start = max(total - int(m.group(2)), 0)
            if start > end or start >= total:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        if col == "log":
            # The build wrote this text: shown as text, and never run as anything.
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.end_headers()
        left = end - start + 1
        with open(p, "rb") as f:
            f.seek(start)
            while left > 0:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        return None

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.who():
            return None
        # A form posted from another site carries its own Origin; the portal's forms carry ours.
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/") != self.server.cfg["portal_url"].rstrip("/"):
            return self.send(403, "cross-site request refused\n", "text/plain")
        try:
            m = re.fullmatch(r"/play/(\d+)", path)
            if m:
                target = (self.form().get("open") or ["game"])[0]
                sid = self.server.broker.request(int(m.group(1)), self.person, target)
                if not sid:
                    sh = self.shell()
                    return self.page("All slots busy", ui.oops(f"All {self.server.broker.slots} play slots are busy",
                                                               "Try again when a session ends.", 503) + ui.slot_rack(sh), 503, sh=sh)
                return self.redirect(f"/s/{sid}")
            m = re.fullmatch(r"/s/([0-9a-f]{16})/end", path)
            if m:
                self.server.broker.end(m.group(1), self.person)
                return self.redirect(f"/s/{m.group(1)}")
            self.missing("Not found")
        except Forbidden as x:
            self.page("Not yours", ui.oops(ui.e(x), code=403), 403)
        except BadRequest as x:
            self.page("Bad request", ui.oops(ui.e(x), code=400), 400)
        except Exception:  # noqa: BLE001
            self.broke()

    def form(self):
        """A portal form's fields (urlencoded, small). The forms here have one field at most."""
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2048:
            raise BadRequest("form too large")
        raw = self.rfile.read(n).decode("utf-8", errors="replace") if n else ""
        try:
            return urllib.parse.parse_qs(raw, max_num_fields=4)
        except ValueError:
            raise BadRequest("bad form") from None

    def forwarded_path(self):
        """The path Traefik asks about, or "" if it could mean another path once cleaned or
        decoded (a dot segment, a backslash, any %-escape): Traefik may route on the cleaned
        path while this check reads the raw one. Streams and terminals use none of those."""
        path = self.headers.get("X-Forwarded-Uri", "").split("?", 1)[0]
        if "%" in path or "\\" in path or any(seg in (".", "..") for seg in path.split("/")):
            return ""
        return path

    def stream_auth(self):
        """Traefik's forwardAuth for /play/s<n>/: only the person whose live session is on slot n."""
        m = re.match(r"/play/s(\d+)/", self.forwarded_path())
        ok = bool(m) and self.server.broker.stream_ok(int(m.group(1)), self.person)
        self.send(200 if ok else 403, "ok\n" if ok else "not your session\n", "text/plain")

    def cell_owners(self):
        return {c.get("owner") for c in self.server.cfg["clients"].values() if c.get("kind") == "cell"} - {None}

    def term_auth(self):
        """Traefik's forwardAuth for /term/<owner>/, a cell's browser terminal: only that owner."""
        uri = self.forwarded_path()
        m = re.match(r"/term/([a-z][a-z0-9-]*)(/|$)", uri)
        ok = bool(m) and m.group(1) == self.person and self.person in self.cell_owners()
        if not ok:
            log(f"terminal refused: {self.person} for {self.headers.get('X-Forwarded-Uri', '')[:80]!r}")
        self.send(200 if ok else 403, "ok\n" if ok else "not your cell\n", "text/plain")

    # --- the rows the pages are drawn from --------------------------------------------------------

    def rows(self, sql, args=()):
        with self.server.depot.db() as db:
            return db.execute(sql, args).fetchall()

    def builds(self, where="1", args=()):
        return self.rows(f"SELECT * FROM builds WHERE {where} ORDER BY at DESC, id DESC", args)

    def plays(self, where="1", args=(), limit=500):
        """Ended sessions someone watched, newest first: who, when, how long, and the recording."""
        return self.rows(f"SELECT * FROM sessions WHERE state='ended' AND viewer_seconds > 0 AND {where} "
                         f"ORDER BY at DESC LIMIT {int(limit)}", args)

    def prototypes(self, where="1", args=()):
        """Each prototype's newest version, newest first."""
        return self.rows("SELECT * FROM prototypes p WHERE version = (SELECT MAX(version) FROM prototypes q "
                         f"WHERE q.game=p.game AND q.issue=p.issue) AND {where} ORDER BY at DESC, id DESC LIMIT 200", args)

    def titles(self):
        """MR titles by (game, number), from the builds still in the depot."""
        return {(b["game"], b["mr_iid"]): b["mr_title"]
                for b in self.rows("SELECT game, mr_iid, mr_title FROM builds WHERE mr_iid IS NOT NULL")}

    def transcript(self, sha):
        """A transcript's lines, read from its object once (an object never changes)."""
        said = self.server.said
        if sha not in said:
            if len(said) > 256:
                said.clear()
            with open(self.server.depot.path(sha), "rb") as f:
                said[sha] = read_transcript(f.read())
        return said[sha]

    # --- pages -----------------------------------------------------------------------------------

    def home(self):
        sh = self.shell()
        body = ui.home(sh, self.builds(), self.plays(), self.prototypes(), self.titles())
        self.page("Studio", body, sh=sh, live="auto")

    # --- what the portal's script reads -----------------------------------------------------------

    def stamp(self):
        """A short mark of what the pages show. It changes when a build, a session, a prototype
        or an MR's state does, and not while a session merely runs."""
        with self.server.depot.db() as db:
            rows = [tuple(db.execute(q).fetchone()) for q in (
                "SELECT COUNT(*), MAX(at), SUM(mr_state='opened'), SUM(mr_state='merged') FROM builds",
                ("SELECT COUNT(*), MAX(at), MAX(ended_at), MAX(files_at), COUNT(transcript), SUM(state='live'), "
                 "SUM(state='starting'), SUM(state='requested') FROM sessions"),
                "SELECT COUNT(*), MAX(at) FROM prototypes")]
        return hashlib.sha256(repr(rows).encode()).hexdigest()[:12]

    def live_json(self):
        """The play slots in use, this person's running session, and the mark of everything else."""
        b = self.server.broker
        active = b.active()
        mine = next((s for s in active if s["person"] == self.person), None)
        self.json({"stamp": self.stamp(), "slots": b.slots, "used": sorted({s["slot"] for s in active}),
                   "mine": {k: mine[k] for k in ("id", "state", "slot", "game")} if mine else None})

    def index_json(self):
        """Where a person can go, and what they can play, as text for the script's go-to list."""
        mine = next((s for s in self.server.broker.active() if s["person"] == self.person), None)
        self.json({"items": ui.places(ui.work(self.builds(), self.plays()), self.prototypes(), self.plays(limit=30),
                                      self.person if self.person in self.cell_owners() else None, mine)})

    def games_page(self):
        sh = self.shell()
        self.page("Games", ui.games_page(sh, self.builds(), self.plays(), self.prototypes()), sh=sh)

    def game_page(self, game):
        builds, protos = self.builds("game=?", (game,)), self.prototypes("game=?", (game,))
        plays = self.plays("game=?", (game,))
        if not builds and not protos and not plays:
            return self.missing(ui.e(game), "No builds, sessions or prototypes of a game by this name.")
        sh = self.shell()
        return self.page(game, ui.game_page(sh, game, builds, plays, protos, self.titles()), sh=sh)

    def sessions_page(self):
        q = self.query()
        game, who = (q.get("game") or [""])[0], (q.get("person") or [""])[0]
        game, who = game if NAME_RE.match(game) else "", who if PERSON_RE.match(who) else ""
        every = self.plays()
        plays = [s for s in every if (not game or s["game"] == game) and (not who or s["person"] == who)]
        sh = self.shell()
        self.page("Sessions", ui.sessions_page(sh, plays[:60], self.titles(), sorted({s["game"] for s in every}),
                                               sorted({s["person"] for s in every}), game, who), sh=sh)

    def prototypes_page(self):
        sh = self.shell()
        self.page("Prototypes", ui.prototypes_page(sh, self.prototypes()), sh=sh)

    def activity_page(self):
        sh = self.shell()
        versions = self.rows("SELECT * FROM prototypes ORDER BY at DESC LIMIT 200")
        self.page("Activity", ui.activity_page(sh, self.builds(), self.plays(limit=200), versions), sh=sh)

    def search_page(self):
        q = " ".join((self.query().get("q") or [""])[0].split())[:80]
        sh = self.shell(q)
        self.page(f"Find: {q}" if q else "Find", ui.search_page(sh, q, self.find(q)), sh=sh)

    def find(self, q):
        """What a search finds: games, pieces of work, prototypes and sessions by their names,
        numbers, revisions and people, and lines of what was said in recorded sessions."""
        found = {"games": [], "work": [], "protos": [], "sessions": [], "said": [], "titles": self.titles()}
        if not q:
            return found
        builds, plays, protos = self.builds(), self.plays(), self.prototypes()
        ws, low = ui.work(builds, plays), q.lower()
        m = re.fullmatch(r"([!#])(\d{1,9})", q)
        if m and m.group(1) == "!":
            found["work"] = [w for w in ws if w["iid"] == int(m.group(2))]
            found["sessions"] = [s for s in plays if s["mr_iid"] == int(m.group(2))][:12]
            return found
        if m:
            found["protos"] = [p for p in protos if p["issue"] == int(m.group(2))]
            return found
        hexq = bool(re.fullmatch(r"[0-9a-f]{6,40}", low))
        found["games"] = [g for g in ui.game_summaries(ws, plays, protos) if low in g["game"]]
        found["work"] = [w for w in ws if low in (w["title"] or "").lower()
                         or (hexq and any(b["revision"].startswith(low) for b in w["builds"]))][:40]
        found["protos"] = [p for p in protos if low in p["title"].lower() or low in (p["note"] or "").lower()][:24]
        found["sessions"] = [s for s in plays if low in s["person"].lower()
                             or (hexq and (s["id"].startswith(low) or s["revision"].startswith(low)))][:12]
        if len(low) >= 2:
            for s in plays[:200]:
                if not s["transcript"] or not self.server.depot.has(s["transcript"]):
                    continue
                shift = s["voice_start"] - s["recording_start"] if s["voice_start"] and s["recording_start"] else 0
                for ln in self.transcript(s["transcript"])["lines"]:
                    if low in ln["text"].lower():
                        found["said"].append((s, ln["from"] + shift, ln["text"]))
                if len(found["said"]) >= 40:
                    break
            found["said"] = found["said"][:40]
        return found

    def session_page(self, sid):
        s = self.server.broker.session(sid)
        # A running session is its person's alone; an ended one, with its recording, is the studio's.
        if not s or (s["person"] != self.person and s["state"] in ACTIVE):
            return self.missing("No such session of yours")
        if s["state"] == "live":
            # The stream in this page, over the studio's own bar: the ways out are on the page
            # the person is playing on. Only this slot's stream may be framed here.
            b = self.server.broker
            title = self.titles().get((s["game"], s["mr_iid"])) if s["mr_iid"] else None
            return self.page(f"Playing {s['game']}",
                             ui.player_page(s, sid, b.idle.total_seconds() // 60, b.cap.total_seconds() / 3600, title),
                             stream=f'/play/s{int(s["slot"])}/')
        if s["state"] in ACTIVE:
            return self.page(f"Starting {s['game']}", ui.starting_page(s, sid), head='<meta http-equiv="refresh" content="2">')
        return self.ended_page(s, sid)

    def ended_page(self, s, sid):
        depot = self.server.depot
        try:
            start = max(int((self.query().get("t") or ["0"])[0]), 0)
        except ValueError:
            start = 0
        lines, said_shift, said_note = [], None, ""
        if s["voice"]:
            if s["transcript"] and depot.has(s["transcript"]):
                lines = self.transcript(s["transcript"])["lines"]
                said_shift = s["voice_start"] - s["recording_start"] if s["voice_start"] and s["recording_start"] else None
            elif s["files_at"] and (now() - dt.datetime.fromisoformat(s["files_at"])).total_seconds() < 3 * 3600:
                said_note = ("The Forge is writing down what was said. It takes about half as long as "
                             "the talking did; reload to see it.")
        events, events_shift = [], None
        if s["timeline"] and depot.has(s["timeline"]):
            with open(depot.path(s["timeline"]), "rb") as f:
                tl = read_timeline(f.read())
            events = tl["events"]
            # The player starts before the session is ready, and the recording when it's ready.
            if tl["wall"] and s["recording"] and s["recording_start"]:
                events_shift = tl["wall"] - s["recording_start"]
        wait = bool(not s["recording"] and not s["files_at"] and s["ended_at"]
                    and (now() - dt.datetime.fromisoformat(s["ended_at"])).total_seconds() < 600)
        title = self.titles().get((s["game"], s["mr_iid"])) if s["mr_iid"] else None
        again = self.rows("SELECT id FROM builds WHERE id=? AND target='linux'", (s["build"],))
        sh = self.shell()
        body = ui.ended_page(sh, s, sid, start, lines, said_shift, said_note, events, events_shift, wait,
                             depot.session_days, title, again[0]["id"] if again else None)
        return self.page(f"{s['game']} ended", body, head='<meta http-equiv="refresh" content="5">' if wait else "", sh=sh)

    def prototype_file(self, game, issue, version):
        """The prototype itself, for the frame on its page and nothing else. A browser says what
        a request is for (Sec-Fetch-Dest); anything but a frame is sent to the page, so the
        file never runs as a window of its own, where nothing would stop it going elsewhere."""
        p = self.rows("SELECT * FROM prototypes WHERE game=? AND issue=? AND version=?", (game, issue, version))
        if not p or not self.server.depot.has(p[0]["object"]):
            return self.missing("No such prototype")
        if self.headers.get("Sec-Fetch-Dest") != "iframe":
            return self.redirect(f"/p/{game}/{issue}?v={version}")
        path = self.server.depot.path(p[0]["object"])
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(os.path.getsize(path)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", PROTOTYPE_CSP)
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)
        return None

    def prototype_page(self, game, issue):
        vs = self.rows("SELECT * FROM prototypes WHERE game=? AND issue=? ORDER BY version DESC", (game, issue))
        if not vs:
            return self.missing(f"{ui.e(game)} #{issue}", "No prototype for this issue (yet, or it was removed after its time).")
        q = self.query()
        try:
            want = int((q.get("v") or ["0"])[0])
        except ValueError:
            want = 0
        p = next((x for x in vs if x["version"] == want), vs[0])
        # A tuning (the knobs' line of text, speed=7&jump=9.5), pasted into the box below or
        # carried in a link: it rides after # in the frame's address, where the knobs read it.
        # Names and numbers only; anything else is dropped whole.
        tune = (q.get("k") or [""])[0].strip().replace("&", ",")
        if not TUNE_RE.fullmatch(tune):
            tune = ""
        sh = self.shell()
        body = ui.prototype_page(sh, game, issue, p, vs, tune, self.server.depot.prototype_days)
        return self.page(f"{game} prototype #{issue}", body, csp=FRAME_PAGE_CSP, sh=sh)

    def mr(self, game, iid):
        bs = self.builds("game=? AND mr_iid=?", (game, iid))
        if not bs:
            return self.missing(f"{ui.e(game)} !{iid}", "No builds for this MR.")
        sh = self.shell()
        plays = self.plays("game=? AND mr_iid=?", (game, iid), 50)
        return self.page(f"{game} !{iid}", ui.mr_page(sh, game, iid, bs, plays, self.titles()), sh=sh)

    def revision(self, game, rev):
        bs = self.builds("game=? AND revision=?", (game, rev))
        if not bs:
            return self.missing(f"{ui.e(game)} {ui.rev(rev)}", "No build of this revision in the depot (yet).")
        sh = self.shell()
        plays = self.plays("game=? AND revision=?", (game, rev), 50)
        return self.page(f"{game} {rev[:10]}", ui.revision_page(sh, game, rev, bs, plays, self.titles()), sh=sh)


class PortalServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.static = Static()
        self.heard = {}          # when each cell and the Forge last spoke to the hub (main shares the API's)
        self.said = {}           # transcripts already read, by object


# --- main --------------------------------------------------------------------------------------

def listen(addr):
    host, _, port = addr.rpartition(":")
    return host, int(port)


def gc_loop(depot, hours):
    while True:
        try:
            depot.gc()
        except Exception:  # noqa: BLE001
            log("gc failed:\n" + traceback.format_exc())
        time.sleep(hours * 3600)


def sweep_loop(broker, seconds):
    """Session limits hold even when the Forge has stopped syncing."""
    while True:
        time.sleep(seconds)
        try:
            with broker.lock:
                broker.sweep()
        except Exception:  # noqa: BLE001
            log("sweep failed:\n" + traceback.format_exc())


def main():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    depot = Depot(cfg)
    broker = Broker(cfg, depot)
    zone = cfg.get("timezone") or "UTC"
    if not ui.set_zone(zone):
        log(f"portal: this host doesn't know the zone {zone!r}; its days are UTC's")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cfg["tls"]["cert"], cfg["tls"]["key"])
    ctx.load_verify_locations(cfg["tls"]["ca"])
    ctx.verify_mode = ssl.CERT_REQUIRED

    api = TLSServer(listen(cfg["listen_api"]), ApiHandler)
    api.ctx, api.cfg, api.depot, api.broker = ctx, cfg, depot, broker
    portal = PortalServer(listen(cfg["listen_portal"]), PortalHandler)
    portal.cfg, portal.depot, portal.broker = cfg, depot, broker
    api.heard = portal.heard

    threading.Thread(target=api.serve_forever, daemon=True).start()
    threading.Thread(target=gc_loop, args=(depot, 6), daemon=True).start()
    threading.Thread(target=sweep_loop, args=(broker, 30), daemon=True).start()
    log(f"studio-hubd {VERSION}: api {cfg['listen_api']} (mTLS, {len(cfg['clients'])} clients), "
        f"portal {cfg['listen_portal']}, depot {cfg['depot']}, {broker.slots} play slots")
    portal.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
