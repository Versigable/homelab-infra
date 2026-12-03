"""What the portal's pages look like (studio-hubd's :8080, the pages people see).

studio-hubd decides who may see what and reads the depot; this module turns the rows it hands
over into HTML. Nothing here opens a file or a socket: a function gets plain values and gives
back text, so a page can be drawn in a test, or by the preview, from made-up rows.

Everything that came from outside the hub (an MR's title, an asset's name, a prototype's note,
a timeline's fields, what a speech model heard) is text to the browser and never markup: it
goes through e(). A link out of the portal is followed only when it's https.

The look lives in portal_static/portal.css. The pages work with no script at all: every action
is a link or a form. portal_static/portal.js, when studio-hubd lets a page run it, only adds
to that (see its head); the page that frames a prototype never runs it.
"""

import datetime as dt
import html
import json
import urllib.parse
import zlib
import zoneinfo

ACTIVE = ("requested", "starting", "live")
DAYS = 14                      # the span of the small day-by-day pictures


# The studio's own zone: where "today" starts, and the time shown to whoever points at "14 h
# ago". studio-hubd sets it from its settings (set_zone); the depot's times stay UTC.
ZONE = dt.timezone.utc


def now():
    return dt.datetime.now(dt.timezone.utc)


def set_zone(name):
    """Count days and show times in this zone (a tz name, America/Denver). False, and UTC
    stays, if this host doesn't know it."""
    global ZONE
    try:
        ZONE = zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, TypeError):
        return False
    return True


def here(t):
    return t.astimezone(ZONE)


def today():
    return here(now()).date()


def e(s):
    return html.escape(str(s if s is not None else ""))


def when(at):
    """An ISO time from the depot as an aware datetime, or None."""
    try:
        t = dt.datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def size(n):
    return f"{(n or 0) / 1e6:.1f} MB"


def age(at):
    s = (now() - dt.datetime.fromisoformat(at)).total_seconds()
    if s < 60:
        return "just now"
    return f"{int(s // 60)} min ago" if s < 3600 else f"{int(s // 3600)} h ago" if s < 86400 else f"{int(s // 86400)} d ago"


def ago(at):
    """A time as "14 h ago", with the moment itself for whoever points at it."""
    t = when(at)
    if not t:
        return ""
    t = here(t)
    return f'<time datetime="{e(t.isoformat(timespec="seconds"))}" title="{t:%d %b %Y, %H:%M} {e(t.tzname())}">{age(at)}</time>'


def clock(seconds):
    s = int(seconds or 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def span(seconds):
    """How long, in words: 45 s, 2 min, 1 h 12 min."""
    s = int(seconds or 0)
    if s < 60:
        return f"{s} s"
    return f"{s // 60} min" if s < 3600 else f"{s // 3600} h {s % 3600 // 60} min"


def opened_text(s):
    """" on the Stage" / " on the Stage: <id>" for a session that didn't open the game."""
    o = s["open_target"] or "game"
    return "" if o == "game" else " on the Stage" + (f": {o[6:]}" if o.startswith("stage:") else "")


def out_link(url):
    """A link out of the portal, or None: https only, whatever a manifest said."""
    return url if isinstance(url, str) and url.startswith("https://") else None


def count(n, word):
    """3 builds, 1 build."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def tint(name):
    """One of eight tints for a name (a game, a person), always the same one for the same name."""
    return f"c{zlib.adler32(str(name).encode()) % 8}"


def letters(name):
    """A game's two letters for its tile: its words' initials, or a single word's first two."""
    words = [w for w in str(name).split("-") if w]
    if len(words) > 1:
        return (words[0][0] + words[1][0]).upper()
    return (words[0][:2] if words else "?").capitalize()


# --- small pieces ------------------------------------------------------------------------------

ICONS = {
    "play": '<path d="M7 4.5v15l12-7.5z" fill="currentColor" stroke="none"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "dot": '<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
    "terminal": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9l3 3-3 3M13 15h4"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/>',
    "film": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9.5l4.5 2.5-4.5 2.5z" fill="currentColor"/>',
    "merge": '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="12" r="2"/>'
             '<path d="M6 8v8M6 8c0 4 4 4 10 4"/>',
    "pr": '<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>'
          '<path d="M6 8v8M18 16v-6a3 3 0 00-3-3h-3M14 4l-3 3 3 3"/>',
    "out": '<path d="M14 5h5v5M19 5l-8 8M11 7H6.5A1.5 1.5 0 005 8.5v9A1.5 1.5 0 006.5 19h9a1.5 1.5 0 001.5-1.5V13"/>',
    "cube": '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/>',
    "flask": '<path d="M9 3h6M10 3v6l-5 9a2 2 0 002 3h10a2 2 0 002-3l-5-9V3M7.5 15h9"/>',
    "pulse": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "sliders": '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    "file": '<path d="M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6"/>',
    "stage": '<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5"/>',
    "chev": '<path d="M9 6l6 6-6 6"/>',
    "person": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0116 0"/>',
    "pad": '<rect x="2" y="7" width="20" height="10" rx="5"/><path d="M7 10v4M5 12h4"/>'
           '<circle cx="15.5" cy="11" r=".6" fill="currentColor"/><circle cx="17.5" cy="13" r=".6" fill="currentColor"/>',
    "grid": '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/>'
            '<rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none"/>',
    "talk": '<path d="M5 5h14a2 2 0 012 2v8a2 2 0 01-2 2h-7l-5 4v-4H5a2 2 0 01-2-2V7a2 2 0 012-2z"/>',
    "wave": '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10v4"/>',
    "spark": '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>',
    "warn": '<path d="M12 4l9 16H3zM12 10v4M12 17v.5"/>',
    "back": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    "full": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "again": '<path d="M20 12a8 8 0 11-2.6-5.9M20 4v5h-5"/>',
}

LOGO = ('<svg class="mark" viewBox="0 0 32 32" aria-hidden="true"><defs><linearGradient id="ember" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#ffb648"/><stop offset=".55" stop-color="#ff6b35"/>'
        '<stop offset="1" stop-color="#ff2e7e"/>'
        '</linearGradient></defs><rect x="1" y="1" width="30" height="30" rx="9" fill="url(#ember)"/>'
        '<path d="M12.5 9v14l11-7z" fill="#170a08"/>'
        '<path d="M8 9v14" stroke="#170a08" stroke-width="2.6" stroke-linecap="round"/></svg>')


def icon(name, cls=""):
    return f'<svg class="i{" " + cls if cls else ""}" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


def avatar(name):
    return f'<span class="av {tint(name)}" aria-hidden="true">{e(str(name)[:1].upper())}</span>'


def person(name):
    return f'<span class="who">{avatar(name)}{e(name)}</span>'


def game_tile(game, big=False):
    return f'<span class="tile {tint(game)}{" big" if big else ""}" aria-hidden="true">{e(letters(game))}</span>'


def rev(r):
    return f"<code>{e(str(r)[:10])}</code>"


STATES = {"opened": ("open", "pr"), "merged": ("merged", "merge"), "closed": ("closed", "x"), "locked": ("locked", "x")}


def state(st):
    """An MR's state as a mark and a word."""
    label, ic = STATES.get(st, ("no MR", "dot"))
    return f'<span class="st st-{e(st) if st in STATES else "none"}">{icon(ic)}{label}</span>'


def steps_of(g):
    """A build's gate steps from its stored JSON: (name, passed, tests passed, tests in all),
    the counts None unless they're numbers. Whatever a manifest said, this is all a page uses."""
    try:
        g = json.loads(g) if isinstance(g, str) else g
    except ValueError:
        return []
    steps = g.get("steps") if isinstance(g, dict) else None
    out = []
    for s in steps if isinstance(steps, list) else []:
        if not isinstance(s, dict):
            continue
        t = s.get("tests") if isinstance(s.get("tests"), dict) else {}
        n, total = (v if isinstance(v, int) and not isinstance(v, bool) else None for v in (t.get("passed"), t.get("total")))
        out.append((s.get("step"), bool(s.get("passed")), n, total))
    return out


def gates(g):
    """A build's gates: each step a mark and its name, with its tests counted."""
    out = []
    for step, ok, n, total in steps_of(g):
        tests = f" <b>{n}/{total}</b>" if n is not None and total is not None else ""
        out.append(f'<span class="gate {"ok" if ok else "bad"}" title="{e(step)}: {"passed" if ok else "failed"}">'
                   f'{icon("check" if ok else "x")}{e(step)}{tests}</span>')
    return f'<span class="gates">{"".join(out)}</span>'


def tests_total(g):
    """How many tests a build's gates ran and passed, all steps together."""
    return sum(n or 0 for _, _, n, _ in steps_of(g))


def play_form(build_id, target, label, cls="btn go", ic="play"):
    """A Play button: a POST to /play/<build> carrying what to open."""
    hidden = "" if target == "game" else f'<input type="hidden" name="open" value="{e(target)}">'
    return (f'<form method="post" action="/play/{int(build_id)}">{hidden}'
            f'<button class="{cls}">{icon(ic) if ic else ""}{label}</button></form>')


def assets_of(b):
    """A Linux build's Stage assets, the ones its MR added first."""
    if b["target"] != "linux" or not b["catalog"]:
        return []
    try:
        cat = json.loads(b["catalog"])
    except ValueError:
        return []
    assets = cat.get("assets") if isinstance(cat, dict) else None
    assets = [a for a in assets if isinstance(a, dict) and "id" in a and "name" in a] if isinstance(assets, list) else []
    return sorted(assets, key=lambda a: not a.get("new"))


def stage_buttons(b):
    """The Stage, and each asset on it, as buttons."""
    out = [play_form(b["id"], "stage", "Stage", "stage", "stage")]
    for a in assets_of(b):
        mark = ' <span class="new">new</span>' if a.get("new") else ""
        out.append(play_form(b["id"], f"stage:{a['id']}", f"{e(a['name'])}{mark}", "stage", None))
    return "".join(out)


def stage_picker(b, what):
    """A Stage button that opens the build's assets to choose from (the browser's own popover)."""
    assets = assets_of(b)
    if not assets:
        return ""
    fresh = sum(1 for a in assets if a.get("new"))
    pid = f"stage-{int(b['id'])}"
    return (f'<button class="btn" popovertarget="{pid}">{icon("stage")}Stage'
            f'<span class="count">{len(assets)}</span>{"<span class=new>new</span>" if fresh else ""}</button>'
            f'<div class="sheet" id="{pid}" popover><h3>{icon("stage")}On the Stage</h3><p class="dim">{what}: open the Stage, '
            f'or go straight to one asset. What you tune there comes back with the session.</p>'
            f'<div class="assets">{stage_buttons(b)}</div></div>')


def days_bars(values, unit, cls=""):
    """A count per day as small columns, oldest first, today last and in the accent. Each
    column says its own day and number to whoever points at it."""
    w, h, gap = 6, 28, 2
    top = max(values) or 1
    out = []
    for i, v in enumerate(values):
        day = today() - dt.timedelta(days=len(values) - 1 - i)
        bar = max(round(v / top * (h - 2)), 2)
        kind = "now" if i == len(values) - 1 else "" if v else "zero"
        out.append(f'<rect x="{i * (w + gap)}" y="{h - bar}" width="{w}" height="{bar}" rx="1.5"'
                   f'{f" class={kind}" if kind else ""}><title>{day:%d %b}: {e(unit(v))}</title></rect>')
    width = len(values) * (w + gap) - gap
    return (f'<svg class="days {cls}" viewBox="0 0 {width} {h}" width="{width}" height="{h}" role="img" '
            f'aria-label="The last {len(values)} days, day by day">{"".join(out)}</svg>')


def per_day(rows, key=lambda r: 1, days=DAYS):
    """Rows (each with "at") added up by day over the last days, oldest first."""
    out = [0] * days
    for r in rows:
        t = when(r["at"])
        if t:
            back = (today() - here(t).date()).days
            if 0 <= back < days:
                out[days - 1 - back] += key(r)
    return out


def stat(label, value, sub="", extra="", href=None):
    inner = (f'<span class="label">{label}</span><span class="value">{value}</span>'
             f'{f"<span class=sub>{sub}</span>" if sub else ""}{extra}')
    return f'<a class="stat" href="{href}">{inner}</a>' if href else f'<div class="stat">{inner}</div>'


def empty(text, ic="spark"):
    return f'<p class="empty">{icon(ic)}{text}</p>'


def section(title, body, ic=None, more=None, ident=None):
    more = f'<a class="more" href="{more[0]}">{more[1]}{icon("chev")}</a>' if more else ""
    return (f'<section{f" id={ident}" if ident else ""}><div class="head"><h2>{icon(ic) if ic else ""}{title}</h2>{more}</div>'
            f'{body}</section>')


def crumbs(*parts):
    """Where this page sits: (label, href) pairs, the last with no link."""
    out = []
    for label, href in parts:
        out.append(f'<a href="{href}">{label}</a>' if href else f"<span>{label}</span>")
    return f'<nav class="crumbs" aria-label="Where you are">{icon("chev").join(out)}</nav>'


# --- the frame every page sits in --------------------------------------------------------------

NAV = (("/", "Overview", "pulse"), ("/games", "Games", "pad"), ("/sessions", "Sessions", "film"),
       ("/prototypes", "Prototypes", "flask"), ("/activity", "Activity", "clock"))


def nav_of(path):
    """Which of the frame's links a path belongs under."""
    for prefix, where in (("/g/", "/games"), ("/games", "/games"), ("/s/", "/sessions"), ("/sessions", "/sessions"),
                          ("/p/", "/prototypes"), ("/prototypes", "/prototypes"), ("/activity", "/activity")):
        if path.startswith(prefix):
            return where
    return "/" if path == "/" else None


class Shell:
    """What the frame around every page shows: who is looking and where, the play slots, and
    when the Forge and the cells last spoke to the hub."""

    def __init__(self, person, path="/", static=None, slots=4, active=(), has_cell=False, heard=(), version="",
                 keep=None, query=""):
        self.person, self.path, self.slots, self.active = person, path, slots, list(active)
        self.static = static or (lambda name: f"/static/{name}")
        self.has_cell, self.heard, self.version = has_cell, list(heard), version
        self.keep = keep or {}
        self.query = query
        # Set by studio-hubd for a page that runs the portal's script: its address and hash, the
        # mark of what the pages show, and whether the script may reload this page by itself.
        self.script, self.stamp, self.live = None, "", ""

    def forge(self):
        """The Forge's line among those heard from: (name, kind, owner, seconds) or None."""
        return next((h for h in self.heard if h[1] == "forge"), None)

    def meter(self):
        used = {s["slot"] for s in self.active}
        pips = "".join(f'<i class="{"on" if n in used else ""}"></i>' for n in range(self.slots))
        text = f"{len(used)} of {self.slots} play slots in use"
        return (f'<a class="slots" href="/#forge" title="{text}"><span class="pips">{pips}</span>'
                f'<span class="n">{len(used)}/{self.slots}</span><span class="sr">{text}</span></a>')

    def mine(self):
        """This person's running session, if they have one."""
        return next((s for s in self.active if s["person"] == self.person), None)

    def now_playing(self):
        """A strip under the frame's top on every page while this person has a session: what it
        is, the way back to it, and End. Not on the session's own page, which says all of it."""
        s = self.mine()
        if not s or self.path == f'/s/{s["id"]}':
            return ""
        live = s["state"] == "live"
        return (f'<aside class="nowplaying" data-sid="{e(s["id"])}" aria-label="Your session"><span class="lamp"></span>'
                f'<span class="what">Your session: <strong>{e(s["game"])}</strong>{e(opened_text(s))} is '
                f'<span class="state">{e(s["state"])}</span> on slot s{int(s["slot"])}</span>'
                f'<a class="btn sm go" href="/s/{e(s["id"])}">{icon("play")}{"Back to the game" if live else "Open it"}</a>'
                f'{end_form(s["id"], "End session", "btn sm end")}</aside>')

    def heard_line(self):
        out = []
        for name, kind, _owner, secs in self.heard:
            name = "the Forge" if kind == "forge" else name
            if secs is None:
                out.append(f'<span class="hb off" title="Not heard from since the hub started">{icon("dot")}{e(name)}</span>')
            else:
                quiet = secs > 180
                out.append(f'<span class="hb {"quiet" if quiet else "on"}" title="Last spoke to the hub {span(secs)} ago">'
                           f'{icon("dot")}{e(name)}{f" · quiet {span(secs)}" if quiet else ""}</span>')
        return "".join(out)

    def page(self, title, body, head="", cls="", bare=False):
        """A page in the frame. bare: the body alone fills the window (a running session, which
        brings its own bar)."""
        script = f'<script src="{self.script[0]}" integrity="{self.script[1]}" defer></script>' if self.script else ""
        marks = f' data-stamp="{e(self.stamp)}"' + (f' data-live="{e(self.live)}"' if self.live else "") if self.script else ""
        top = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="dark">
<title>{e(title)}</title><link rel="icon" type="image/svg+xml" href="{self.static("favicon.svg")}">
<link rel="stylesheet" href="{self.static("portal.css")}">{script}{head}</head>
<body class="{cls}"{marks}>"""
        if bare:
            return f"{top}{body}</body></html>"
        here = nav_of(self.path)
        links = "".join(f'<a href="{href}"{" class=on aria-current=page" if href == here else ""}>{icon(ic)}<span>{label}</span></a>'
                        for href, label, ic in NAV)
        term = (f'<a class="btn sm term" href="/term/{e(self.person)}/" target="_blank" rel="noopener" '
                f'title="cell-{e(self.person)}: sign-ins, pairing with your agents">{icon("terminal")}<span>Your cell</span>'
                f'</a>'
                if self.has_cell else "")
        keep = self.keep
        kept = (f'Builds are kept {keep["build"]} days, recordings {keep["session"]}, prototypes {keep["prototype"]}.'
                if keep else "")
        return f"""{top}<a class="skip" href="#main">Skip to the page</a>
<div class="frametop"><header class="top"><a class="brand" href="/" aria-label="Studio, the overview">{LOGO}<span>Studio</span></a>
<nav class="nav" aria-label="Studio">{links}</nav>
<form class="find" action="/search" role="search">{icon("search")}<input type="search" name="q" value="{e(self.query)}"
 placeholder="Find a game, an MR, something said…" aria-label="Find in the studio" autocomplete="off" maxlength="80"></form>
{self.meter()}{term}<span class="me" title="Signed in through Authentik">{avatar(self.person)}<span>{e(self.person)}</span></span>
</header>{self.now_playing()}</div><main id="main">{body}</main>
<footer class="foot"><span class="hbs">{self.heard_line()}</span><span>{kept}</span>
<span class="dim">studio-hubd {e(self.version)}</span></footer></body></html>"""


# --- pieces of work: an MR's builds together ---------------------------------------------------

def work(builds, plays):
    """Builds (newest first) gathered into pieces of work: an MR's builds together, a build
    with no MR alone by its revision. Each knows its newest build, the newest that can be
    played here, and the play sessions of its revisions. Open MRs first, then newest first."""
    by_rev = {}
    for s in plays:
        by_rev.setdefault((s["game"], s["revision"]), []).append(s)
    out, seen = [], {}
    for b in builds:
        key = (b["game"], b["mr_iid"] or b["revision"])
        w = seen.get(key)
        if w is None:
            w = seen[key] = {"game": b["game"], "iid": b["mr_iid"], "title": b["mr_title"], "state": b["mr_state"],
                             "url": out_link(b["mr_url"]), "builds": [], "latest": b, "linux": None, "plays": []}
            out.append(w)
        w["builds"].append(b)
        if w["linux"] is None and b["target"] == "linux":
            w["linux"] = b
    for w in out:
        revs = {b["revision"] for b in w["builds"]}
        w["plays"] = sorted((s for r in revs for s in by_rev.get((w["game"], r), [])), key=lambda s: s["at"], reverse=True)
        newest = w["linux"] or w["latest"]
        w["played_latest"] = any(s["revision"] == newest["revision"] for s in w["plays"])
        w["href"] = (f'/g/{e(w["game"])}/mr/{int(w["iid"])}' if w["iid"]
                     else f'/g/{e(w["game"])}/r/{e(w["latest"]["revision"])}')
    out.sort(key=lambda w: w["state"] != "opened")
    return out


def work_name(w):
    """A piece of work's name as people say it: !9 and its title, or the bare revision."""
    if w["iid"]:
        return f'<span class="ref">!{int(w["iid"])}</span> {e(w["title"])}'
    return f'<span class="ref">no MR</span> {rev(w["latest"]["revision"])}'


def played_chip(w):
    """Whether anyone has played a piece of work's newest build yet: the thing it waits for."""
    if not w["plays"]:
        return f'<span class="chip wait">{icon("warn")}not played yet</span>'
    last = w["plays"][0]
    n = len(w["plays"])
    text = f'played {n}× · last by {e(last["person"])} {ago(last["at"])}'
    if not w["played_latest"]:
        return (f'<span class="chip wait" title="Its newest build has no play session yet">{icon("warn")}'
                f'newest build not played · {text}</span>')
    return f'<span class="chip done">{icon("check")}{text}</span>'


def work_card(w):
    """One piece of work, ready to play: what it is, its gates, whether it's been played, Play."""
    b = w["linux"] or w["latest"]
    actions = ""
    if w["linux"]:
        what = f'{e(w["game"])} {"!" + str(int(w["iid"])) if w["iid"] else e(b["revision"][:10])}'
        actions = f'{stage_picker(b, what)}{play_form(b["id"], "game", "Play")}'
    return (f'<article class="work">{game_tile(w["game"])}<div class="what"><div class="over"><a href="/g/{e(w["game"])}">'
            f'{e(w["game"])}</a>{state(w["state"])}<span class="dim">built {ago(b["at"])} by cell-{e(b["owner"])}</span></div>'
            f'<h3><a href="{w["href"]}">{work_name(w)}</a></h3>'
            f'<div class="facts">{gates(b["gates"])}{played_chip(w)}</div></div>'
            f'<div class="acts">{actions}</div></article>')


def work_rows(ws):
    """Pieces of work as a compact table: for the ones that are merged or closed."""
    out = [('<table class="list"><thead><tr><th>Work</th><th>State</th><th>Newest build</th><th>Gates</th>'
            "<th>Played</th><th>Built</th></tr></thead><tbody>")]
    for w in ws:
        b = w["latest"]
        out.append(f'<tr><td><a href="{w["href"]}">{work_name(w)}</a></td><td>{state(w["state"])}</td>'
                   f'<td><a href="/g/{e(w["game"])}/r/{e(b["revision"])}">{rev(b["revision"])}</a></td>'
                   f'<td>{gates(b["gates"])}</td><td class="num">{len(w["plays"]) or "–"}</td><td>{ago(b["at"])}</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


# --- sessions ----------------------------------------------------------------------------------

def slot_rack(sh):
    """The Forge's play slots, one card each: free, or what's on it and whose it is."""
    by_slot = {s["slot"]: s for s in sh.active}
    out = []
    for n in range(sh.slots):
        s = by_slot.get(n)
        if not s:
            out.append(f'<div class="slot free"><span class="no">s{n}</span><span class="state">free</span></div>')
            continue
        mine = s["person"] == sh.person
        acts = ""
        if mine:
            acts = (f'<div class="acts"><a class="btn sm go" href="/s/{e(s["id"])}">{icon("play")}Open</a>'
                    f'<form method="post" action="/s/{e(s["id"])}/end"><button class="btn sm end">{icon("stop")}End</button>'
                    f'</form></div>')
        live = s["state"] == "live"
        out.append(f'<div class="slot {"live" if live else "warming"}{" mine" if mine else ""}"><span class="no">s{n}</span>'
                   f'<span class="state">{icon("dot")}{e(s["state"])}</span>'
                   f'<strong>{e(s["game"])}{e(opened_text(s))}</strong>'
                   f'<span class="meta">{rev(s["revision"])} · {person(s["person"])}</span>'
                   f'<span class="meta">started {ago(s["at"])} · watched {span(s["viewer_seconds"])}</span>{acts}</div>')
    return f'<div class="rack">{"".join(out)}</div>'


def forge_note(sh):
    """A line under the rack when the Forge has gone quiet: why Play would hang."""
    f = sh.forge()
    if f and f[3] is not None and f[3] > 30:
        return (f'<p class="note warn">{icon("warn")}The Forge last answered {span(f[3])} ago. '
                "A session can't start until it answers again.</p>")
    return ""


def session_badges(s):
    out = []
    if s["voice"]:
        out.append(f'<span class="badge" title="Their microphone was on">{icon("mic")}voice</span>')
    if s["transcript"]:
        out.append(f'<span class="badge" title="What they said, written down">{icon("talk")}said</span>')
    if s["tweaks"]:
        out.append(f'<span class="badge" title="Numbers tuned on the Stage">{icon("sliders")}tuned</span>')
    return "".join(out)


def rec_card(s, titles=None):
    """An ended session as a card: a frame of its recording, who played what, and for how long."""
    sid = e(s["id"])
    if s["recording"]:
        at = min(3, int((s["recording_seconds"] or 0) / 2))
        shot = (f'<video src="/s/{sid}/recording.mp4#t={at}" preload="metadata" muted playsinline tabindex="-1" '
                f'aria-hidden="true"></video><span class="len">{clock(s["recording_seconds"])}</span>'
                f'<span class="go">{icon("play")}</span>')
    else:
        shot = f'<span class="none">{icon("film")}no recording</span>'
    title = (titles or {}).get((s["game"], s["mr_iid"]))
    what = (f'!{int(s["mr_iid"])} {e(title)}' if s["mr_iid"] and title else f'!{int(s["mr_iid"])}' if s["mr_iid"]
            else rev(s["revision"]))
    return (f'<a class="rec" href="/s/{sid}"><span class="shot {tint(s["game"])}">{shot}'
            f'<span class="badges">{session_badges(s)}</span></span>'
            f'<span class="line one"><b>{e(s["game"])}</b>{e(opened_text(s))} <span class="dim">{what}</span></span>'
            f'<span class="line small">{person(s["person"])}<span class="dim">{ago(s["at"])} · watched '
            f'{span(s["viewer_seconds"])}</span>'
            f'</span></a>')


def rec_grid(sessions, titles=None, none="No sessions yet."):
    if not sessions:
        return empty(none, "film")
    return f'<div class="recs">{"".join(rec_card(s, titles) for s in sessions)}</div>'


def past_sessions(sessions, titles=None):
    """A build's or an MR's ended sessions that someone watched."""
    if not sessions:
        return ""
    return section("Sessions", rec_grid(sessions, titles), "film")


# --- prototypes --------------------------------------------------------------------------------

def proto_card(p):
    made = f'<span class="dim">{e(p["made_with"])}</span>' if p["made_with"] else ""
    return (f'<a class="proto-card" href="/p/{e(p["game"])}/{int(p["issue"])}">'
            f'<span class="shot {tint(p["game"])}">{icon("flask")}<span class="hash">#{int(p["issue"])}</span>'
            f'<span class="ver">v{int(p["version"])}</span></span>'
            f'<span class="line one"><b>{e(p["title"])}</b></span>'
            f'<span class="line small"><span>{e(p["game"])}</span>'
            f'<span class="dim">from cell-{e(p["owner"])} · {ago(p["at"])}</span></span>'
            f'{made}</a>')


def proto_grid(protos, none="No prototypes yet. An issue labelled <code>prototype</code> gets one."):
    if not protos:
        return empty(none, "flask")
    return f'<div class="protos">{"".join(proto_card(p) for p in protos)}</div>'


# --- what happened, newest first ---------------------------------------------------------------

def feed_items(builds, plays, protos, limit=40):
    """Builds, play sessions and prototypes as one list of what happened, newest first."""
    items = []
    for b in builds:
        what = f'!{int(b["mr_iid"])} {e(b["mr_title"])}' if b["mr_iid"] else rev(b["revision"])
        href = f'/g/{e(b["game"])}/mr/{int(b["mr_iid"])}' if b["mr_iid"] else f'/g/{e(b["game"])}/r/{e(b["revision"])}'
        items.append((b["at"], "cube", f'cell-{e(b["owner"])} built <a href="{href}">{e(b["game"])} {what}</a>',
                      f'{rev(b["revision"])} · {tests_total(b["gates"])} tests passed · {e(b["target"])}'))
    for s in plays:
        what = f' !{int(s["mr_iid"])}' if s["mr_iid"] else ""
        rec = f'recorded {clock(s["recording_seconds"])}' if s["recording"] else "no recording"
        said = " · with their voice" if s["voice"] else ""
        text = f'{e(s["person"])} played <a href="/s/{e(s["id"])}">{e(s["game"])}{what}</a>{e(opened_text(s))}'
        items.append((s["at"], "film", text, f'watched {span(s["viewer_seconds"])} · {rec}{said}'))
    for p in protos:
        href = f'/p/{e(p["game"])}/{int(p["issue"])}?v={int(p["version"])}'
        text = (f'cell-{e(p["owner"])} published prototype <a href="{href}">{e(p["game"])} #{int(p["issue"])} '
                f'{e(p["title"])}</a>')
        items.append((p["at"], "flask", text, f'v{int(p["version"])}{" · " + e(p["made_with"]) if p["made_with"] else ""}'))
    items.sort(key=lambda i: i[0], reverse=True)
    return items[:limit]


def feed(items, by_day=False):
    if not items:
        return empty("Nothing has happened yet. Builds arrive when an agent's gates pass.", "clock")
    out, day = [], None
    for at, ic, text, detail in items:
        t = when(at)
        if by_day and t and here(t).date() != day:
            day = here(t).date()
            back = (today() - day).days
            label = "Today" if back == 0 else "Yesterday" if back == 1 else f"{day:%A, %d %B}"
            out.append(f'<li class="day">{label}</li>')
        out.append(f'<li><span class="ic">{icon(ic)}</span><span class="txt">{text}<span class="dim">{detail}</span></span>'
                   f"{ago(at)}</li>")
    return f'<ul class="feed">{"".join(out)}</ul>'


# --- pages -------------------------------------------------------------------------------------

def game_summaries(ws, plays, protos):
    """Each game's numbers for its card: open and other work, builds, sessions, prototypes."""
    games = {}
    for w in ws:
        g = games.setdefault(w["game"], {"game": w["game"], "open": 0, "work": 0, "builds": [], "plays": 0, "protos": 0,
                                         "last": w["latest"]["at"], "newest": w})
        g["work"] += 1
        g["open"] += w["state"] == "opened"
        g["builds"] += w["builds"]
        if w["latest"]["at"] > g["last"]:
            g["last"], g["newest"] = w["latest"]["at"], w
    for s in plays:
        if s["game"] in games:
            games[s["game"]]["plays"] += 1
    for p in protos:
        g = games.setdefault(p["game"], {"game": p["game"], "open": 0, "work": 0, "builds": [], "plays": 0, "protos": 0,
                                         "last": p["at"], "newest": None})
        g["protos"] += 1
    return sorted(games.values(), key=lambda g: g["last"], reverse=True)


def num(n, word):
    return f"<span><b>{n}</b> {word}{'' if n == 1 else 's'}</span>"


def game_card(g):
    newest = g["newest"]
    latest = (f'<span class="latest">{work_name(newest)}</span>' if newest else '<span class="latest dim">Prototypes only, so '
                                                                                'far</span>')
    return (f'<a class="game" href="/g/{e(g["game"])}">{game_tile(g["game"], big=True)}'
            f'<span class="name">{e(g["game"])}</span>{latest}'
            f'<span class="nums"><span><b>{g["open"]}</b> open</span>{num(len(g["builds"]), "build")}'
            f'{num(g["plays"], "session")}{num(g["protos"], "prototype")}</span>'
            f'<span class="trend">{days_bars(per_day(g["builds"]), lambda v: count(v, "build"))}'
            f'<span class="dim">last build {ago(g["last"])}</span></span></a>')


def games_grid(games):
    if not games:
        return empty("No builds yet. They arrive when an agent's gates pass.", "pad")
    return f'<div class="games">{"".join(game_card(g) for g in games)}</div>'


def home(sh, builds, plays, protos, titles):
    ws = work(builds, plays)
    ready = [w for w in ws if w["state"] == "opened" and w["linux"]]
    waiting = sum(1 for w in ready if not w["played_latest"])
    recent = [s for s in plays if now() - when(s["at"]) < dt.timedelta(days=DAYS)]
    played = sum(s["viewer_seconds"] for s in recent)
    used = len({s["slot"] for s in sh.active})
    tiles = "".join((
        stat("Open merge requests", len(ready), f"{waiting} waiting for a play" if waiting else "all played", href="#ready"),
        stat(f"Builds, {DAYS} days", sum(per_day(builds)), extra=days_bars(per_day(builds), lambda v: count(v, "build"))),
        stat(f"Played, {DAYS} days", span(played), extra=days_bars(per_day(recent, lambda s: s["viewer_seconds"]), span)),
        stat("Recordings", sum(1 for s in plays if s["recording"]), f'kept {sh.keep.get("session", 30)} days', href="/sessions"),
        stat("Prototypes", len(protos), f'kept {sh.keep.get("prototype", 90)} days', href="/prototypes"),
        stat("Play slots", f"{used}<small> of {sh.slots}</small>", "in use on the Forge",
             extra=f'<span class="meter"><i style="width:{used * 100 // max(sh.slots, 1)}%"></i></span>', href="#forge"),
    ))
    hero = (f'<div class="hero"><div><p class="eyebrow">The studio, right now</p><h1>Welcome back, {e(sh.person)}.</h1>'
            f'<p class="lede">{lede(ready, waiting, sh)}</p></div></div><div class="stats">{tiles}</div>')
    ready_body = ("".join(work_card(w) for w in ready) if ready
                  else empty("Nothing is waiting. An open MR shows up here as soon as its gates pass.", "pad"))
    left = (section("Ready to play", f'<div class="works">{ready_body}</div>', "play", ident="ready")
            + section("What happened", feed(feed_items(builds, plays, protos, 8)), "clock", ("/activity", "Everything")))
    right = (section("Latest sessions", rec_grid(plays[:4], titles, "No one has played a build yet."), "film",
                     ("/sessions", "All sessions"))
             + section("Prototypes", proto_grid(protos[:2]), "flask", ("/prototypes", "All prototypes")))
    rack = slot_rack(sh) if sh.active else (f'<p class="idle">{icon("dot")}All {sh.slots} play slots are free. '
                                            'Press Play on a build and it starts on the Forge.</p>')
    forge = section("On the Forge", rack + forge_note(sh), "spark", ident="forge")
    games = section("Games", games_grid(game_summaries(ws, plays, protos)), "pad", ("/games", "All games"), "games")
    return hero + forge + f'<div class="cols"><div>{left}</div><div>{right}</div></div>' + games


def lede(ready, waiting, sh):
    """The overview's one sentence: what, if anything, waits for this person."""
    mine = [s for s in sh.active if s["person"] == sh.person]
    if mine:
        return (f'Your session of <b>{e(mine[0]["game"])}</b> is {e(mine[0]["state"])} on slot s{int(mine[0]["slot"])}. '
                f'<a href="/s/{e(mine[0]["id"])}">Open it</a>.')
    if waiting:
        return (f'<b>{waiting}</b> open merge request{" has" if waiting == 1 else "s have"} a build nobody has played yet. '
                "Press Play: the Forge streams it to this browser, and the session is recorded for the agents.")
    if ready:
        return "Every open merge request's newest build has been played. Press Play on any of them to go again."
    return "Nothing is waiting for a play. Builds arrive here when an agent's gates pass."


def games_page(sh, builds, plays, protos):
    games = game_summaries(work(builds, plays), plays, protos)
    return (f'<div class="hero slim"><div><p class="eyebrow">Games</p>'
            f'<h1>{len(games)} game{"" if len(games) == 1 else "s"} in the studio</h1>'
            '<p class="lede">Each game is a GitLab project. Its builds, sessions and prototypes gather on its page.</p></div>'
            '</div>'
            + games_grid(games))


def tests_chart(builds):
    """How many tests guarded each build, oldest first: one column per build, the newest in
    the accent, its number on its cap. The builds table below is the same numbers as text."""
    seq = [(b, tests_total(b["gates"])) for b in reversed(builds) if b["target"] == "linux"][-24:]
    if len(seq) < 2:
        return ""
    w, gap, h, top_pad = 18, 6, 96, 16
    top = max(n for _, n in seq) or 1
    out = [f'<line class="base" x1="0" y1="{h + top_pad}" x2="{len(seq) * (w + gap) - gap}" y2="{h + top_pad}"/>']
    for i, (b, n) in enumerate(seq):
        bar = max(round(n / top * h), 2)
        x, y = i * (w + gap), top_pad + h - bar
        last = i == len(seq) - 1
        what = f'!{int(b["mr_iid"])} {b["mr_title"] or ""}' if b["mr_iid"] else b["revision"][:10]
        out.append(f'<a href="/g/{e(b["game"])}/r/{e(b["revision"])}">'
                   f'<path{" class=now" if last else ""} d="M{x},{y + bar} v-{bar - 3} '
                   f'q0,-3 3,-3 h{w - 6} q3,0 3,3 v{bar - 3} z"><title>{e(what)}: {n} tests passed</title></path></a>')
        if last or i == 0:
            out.append(f'<text x="{x + w / 2}" y="{y - 5}" text-anchor="middle">{n}</text>')
    width = len(seq) * (w + gap) - gap
    return (f'<figure class="chart"><figcaption><b>Tests passed, build by build</b>'
            f'<span class="dim">oldest to newest · {seq[0][1]} then, {seq[-1][1]} now</span></figcaption>'
            f'<svg viewBox="0 0 {width} {h + top_pad + 2}" width="{width}" height="{h + top_pad + 2}" role="img" '
            f'aria-label="Tests passed per build, oldest to newest">{"".join(out)}</svg></figure>')


def game_page(sh, game, builds, plays, protos, titles):
    ws = work(builds, plays)
    open_ws = [w for w in ws if w["state"] == "opened"]
    rest = [w for w in ws if w["state"] != "opened"]
    newest = next((w["linux"] for w in ws if w["linux"]), None)
    assets = assets_of(newest) if newest else []
    tiles = "".join((
        stat("Open merge requests", len(open_ws)),
        stat("Builds in the depot", len(builds), extra=days_bars(per_day(builds), lambda v: count(v, "build"))),
        stat("Sessions played", len(plays), span(sum(s["viewer_seconds"] for s in plays)) + " watched" if plays else ""),
        stat("Prototypes", len(protos)),
        stat("On the Stage", len(assets), "assets in the newest build" if assets else "no Stage in the newest build"),
    ))
    head = (crumbs(("Games", "/games"), (e(game), None))
            + f'<div class="hero slim">{game_tile(game, big=True)}<div><p class="eyebrow">Game</p><h1>{e(game)}</h1></div>'
              f'</div>'
            f'<div class="stats">{tiles}</div>')
    body = section("Open merge requests", f'<div class="works">{"".join(work_card(w) for w in open_ws)}</div>' if open_ws
                   else empty("No open merge request has a build right now.", "pr"), "pr")
    if assets and newest:
        body += section("On the Stage", '<p class="dim">The newest build\'s assets. Open one to look at it alone and tune its '
                                        'numbers.</p>'
                        f'<div class="assets">{stage_buttons(newest)}</div>', "stage")
    body += tests_chart(builds)
    if rest:
        body += section("Merged, closed, and builds without an MR", work_rows(rest), "merge")
    body += section("Sessions", rec_grid(plays[:12], titles, "Nobody has played this game's builds yet."), "film",
                    (f"/sessions?game={e(game)}", "All of them") if len(plays) > 12 else None)
    if protos:
        body += section("Prototypes", proto_grid(protos), "flask")
    return head + body


def build_table(bs):
    out = [('<table class="list"><thead><tr><th>Revision</th><th>Target</th><th>Gates</th><th>Size</th><th>From</th>'
            "<th>Built</th><th></th></tr></thead><tbody>")]
    for b in bs:
        play = (f'<td class="acts">{play_form(b["id"], "game", "Play", "btn sm go")}</td>' if b["target"] == "linux"
                else '<td class="dim">not playable here</td>')
        gone = when(b["expires"]) if b["expires"] else None
        keep = f' title="Kept until {here(gone):%d %b %Y}"' if gone else ""
        out.append(f'<tr><td><a href="/g/{e(b["game"])}/r/{e(b["revision"])}">{rev(b["revision"])}</a></td>'
                   f'<td>{e(b["target"])}</td>'
                   f'<td>{gates(b["gates"])}</td><td class="num">{size(b["bytes"])}</td><td>cell-{e(b["owner"])}</td>'
                   f'<td{keep}>{ago(b["at"])}</td>{play}</tr>')
        if assets_of(b):
            out.append(f'<tr class="stage-row"><td colspan="7"><span class="dim">On the Stage</span>{stage_buttons(b)}</td>'
                       f'</tr>')
    out.append("</tbody></table>")
    return "".join(out)


def play_hero(b, what):
    """The big Play for a page about one piece of work: its newest Linux build."""
    if not b:
        return ""
    return (f'<div class="playbar"><div><b>Play {what}</b><span class="dim">The newest build, {rev(b["revision"])}, '
            f'streamed from the Forge and recorded.</span>'
            f'</div>{stage_picker(b, what)}{play_form(b["id"], "game", "Play", "btn go big")}</div>')


def mr_page(sh, game, iid, bs, plays, titles):
    b = bs[0]
    url = out_link(b["mr_url"])
    gitlab = f'<a class="btn sm" href="{e(url)}" target="_blank" rel="noopener">{icon("out")}Open in GitLab</a>' if url else ""
    linux = next((x for x in bs if x["target"] == "linux"), None)
    head = (crumbs(("Games", "/games"), (e(game), f"/g/{e(game)}"), (f"!{iid}", None))
            + f'<div class="hero slim">{game_tile(game, big=True)}<div><p class="eyebrow">{e(game)} · merge request</p>'
            f'<h1><span class="ref">!{iid}</span> {e(b["mr_title"])}</h1><p class="meta">{state(b["mr_state"])}{gitlab}</p>'
            f'</div></div>')
    return (head + play_hero(linux, f"{e(game)} !{iid}") + section("Builds", build_table(bs), "cube")
            + past_sessions(plays, titles))


def revision_page(sh, game, r, bs, plays, titles):
    b = bs[0]
    mr = (f'<a href="/g/{e(game)}/mr/{int(b["mr_iid"])}">!{int(b["mr_iid"])} {e(b["mr_title"])}</a>' if b["mr_iid"] else "no MR")
    linux = next((x for x in bs if x["target"] == "linux"), None)
    head = (crumbs(("Games", "/games"), (e(game), f"/g/{e(game)}"), (e(r[:10]), None))
            + f'<div class="hero slim">{game_tile(game, big=True)}<div><p class="eyebrow">{e(game)} · build</p>'
            f'<h1>{rev(r)}</h1><p class="meta">{state(b["mr_state"])}{mr}</p></div></div>')
    return (head + play_hero(linux, f"{e(game)} {e(r[:10])}") + section("Builds", build_table(bs), "cube")
            + past_sessions(plays, titles))


def sessions_page(sh, plays, titles, games, people, game="", who=""):
    """Every ended session someone watched, newest first, narrowed by game and person."""
    def link(g, p, label, on):
        q = urllib.parse.urlencode({k: v for k, v in (("game", g), ("person", p)) if v})
        return f'<a class="pick{" on" if on else ""}" href="/sessions{e("?" + q) if q else ""}">{label}</a>'
    picks = ('<div class="picks"><span class="dim">Game</span>' + link("", who, "all", not game)
             + "".join(link(g, who, e(g), g == game) for g in games)
             + '<span class="dim">Played by</span>' + link(game, "", "anyone", not who)
             + "".join(link(game, p, e(p), p == who) for p in people) + "</div>")
    total = sum(s["viewer_seconds"] for s in plays)
    return (f'<div class="hero slim"><div><p class="eyebrow">Sessions</p>'
            f'<h1>{len(plays)} session{"" if len(plays) == 1 else "s"}'
            f'{", " + span(total) + " watched" if plays else ""}</h1>'
            f'<p class="lede">Every play session is recorded: the game\'s screen '
            f'and sound, and the player\'s voice when their microphone was on. A recording is kept '
            f'{sh.keep.get("session", 30)} days.</p>'
            f"</div></div>{picks}" + rec_grid(plays, titles, "No session matches."))


def prototypes_page(sh, protos):
    return (f'<div class="hero slim"><div><p class="eyebrow">Prototypes</p>'
            f'<h1>{len(protos)} prototype{"" if len(protos) == 1 else "s"}</h1>'
            '<p class="lede">A prototype is one mechanic as a web toy, written by an agent from an issue so an idea can be '
            'tried '
            f'before it\'s built. It runs shut in its frame. Kept {sh.keep.get("prototype", 90)} days from its newest '
            f'version.</p></div></div>'
            + proto_grid(protos))


def activity_page(sh, builds, plays, protos):
    return ('<div class="hero slim"><div><p class="eyebrow">Activity</p><h1>What happened</h1>'
            '<p class="lede">Builds that passed their gates, sessions people played, and prototypes, newest first.</p></div>'
            '</div>'
            + feed(feed_items(builds, plays, protos, 200), by_day=True))


def search_page(sh, q, found):
    """found: games, work, protos, sessions, said (each a list; said = (session, seconds, text))."""
    n = sum(len(found[k]) for k in ("games", "work", "protos", "sessions", "said"))
    head = (f'<div class="hero slim"><div><p class="eyebrow">Find</p><h1>{n} result{"" if n == 1 else "s"} for “{e(q)}”</h1>'
            '<p class="lede">Games, merge requests, revisions, prototypes, people, and what was said in a recorded session. '
            '<code>!9</code> finds a merge request, <code>#9</code> a prototype.</p></div></div>') if q else (
        '<div class="hero slim"><div><p class="eyebrow">Find</p><h1>Find in the studio</h1>'
        '<p class="lede">Type a game, an MR\'s '
        "title or number, a revision, a person, or something somebody said while playing.</p></div></div>")
    out = [head]
    if found["games"]:
        out.append(section("Games", f'<div class="games">{"".join(game_card(g) for g in found["games"])}</div>', "pad"))
    if found["work"]:
        out.append(section("Merge requests and builds", work_rows(found["work"]), "pr"))
    if found["protos"]:
        out.append(section("Prototypes", proto_grid(found["protos"]), "flask"))
    if found["said"]:
        rows = "".join(f'<li><a href="/s/{e(s["id"])}?t={max(int(at), 0)}"><span class="at">{clock(max(at, 0))}</span></a>'
                       f'<span class="txt">“{e(text)}”<span class="dim">{e(s["person"])} playing {e(s["game"])}'
                       f'{" !" + str(int(s["mr_iid"])) if s["mr_iid"] else ""} · {ago(s["at"])}</span></span></li>'
                       for s, at, text in found["said"])
        out.append(section("Said while playing", f'<ul class="feed said">{rows}</ul>', "talk"))
    if found["sessions"]:
        out.append(section("Sessions", rec_grid(found["sessions"], found.get("titles")), "film"))
    if q and not n:
        out.append(empty("Nothing matches. What's searched: names, titles, revisions, people, and transcripts.", "search"))
    return "".join(out)


def places(ws, protos, plays, cell_owner=None, mine=None):
    """Where a person can go and what they can play, as plain text for the script's go-to list:
    {"k": kind, "t": title, "s": a second line, "u": address} and, for a build that can be
    played, {"post": the Play form's address}. The script shows these as text. mine: the
    person's running session, which comes first: the way back to it, and its end."""
    out = []
    if mine:
        what = f'{mine["game"]}{opened_text(mine)}'
        where = f'{mine["state"]} on slot s{int(mine["slot"])}'
        out += [{"k": "mine", "t": f"Back to your session: {what}", "s": where, "u": f'/s/{mine["id"]}'},
                {"k": "end", "t": f"End your session: {what}", "s": where, "post": f'/s/{mine["id"]}/end'}]
    out += [{"k": "page", "t": label, "u": href} for href, label, _ in NAV]
    if cell_owner:
        out.append({"k": "term", "t": "Your cell's terminal", "s": f"cell-{cell_owner}", "u": f"/term/{cell_owner}/"})

    def name(w):
        if w["iid"]:
            return f'{w["game"]} !{w["iid"]} {w["title"] or ""}'.strip()
        return f'{w["game"]} {w["latest"]["revision"][:10]}'

    for w in ws:
        if w["linux"] and w["state"] == "opened":
            out.append({"k": "play", "t": f"Play {name(w)}", "s": f'the newest build, {age(w["linux"]["at"])}',
                        "post": f'/play/{int(w["linux"]["id"])}'})
    for g in game_summaries(ws, plays, protos):
        out.append({"k": "game", "t": g["game"], "s": f'{g["open"]} open · {count(len(g["builds"]), "build")}',
                    "u": f'/g/{g["game"]}'})
    for w in ws:
        b = w["latest"]
        if w["iid"]:
            out.append({"k": "mr", "t": name(w), "s": f'{STATES.get(w["state"], ("no MR",))[0]} · built {age(b["at"])}',
                        "u": f'/g/{w["game"]}/mr/{int(w["iid"])}'})
        else:
            out.append({"k": "build", "t": name(w), "s": f'no MR · built {age(b["at"])}', "u": f'/g/{w["game"]}/r/{b["revision"]}'})
    for p in protos:
        out.append({"k": "proto", "t": f'{p["game"]} #{p["issue"]} {p["title"]}',
                    "s": f'prototype v{p["version"]} · {age(p["at"])}', "u": f'/p/{p["game"]}/{int(p["issue"])}'})
    for s in plays:
        what = f' !{s["mr_iid"]}' if s["mr_iid"] else ""
        rec = clock(s["recording_seconds"]) if s["recording"] else "no recording"
        out.append({"k": "session", "t": f'{s["person"]} played {s["game"]}{what}{opened_text(s)}',
                    "s": f'{age(s["at"])} · {rec}', "u": f'/s/{s["id"]}'})
    return out


# --- one session -------------------------------------------------------------------------------

MIC = ("<p>The session is recorded: the game's screen and sound. To talk while you play, turn the "
       "microphone on in the stream's side menu; your voice is then recorded with the session. "
       "It's off until you do.</p>")


def session_what(s):
    return f'{e(s["game"])} {rev(s["revision"])}{e(opened_text(s))}'


def end_form(sid, label="End the session", cls="btn end"):
    return f'<form method="post" action="/s/{e(sid)}/end"><button class="{cls}">{icon("stop")}{label}</button></form>'


def starting_page(s, sid):
    """A session on its way: where it stands, and what to know before it opens."""
    steps = (("requested", "Slot reserved"), ("starting", "The Forge is starting the build"), ("live", "Live"))
    at = [k for k, _ in steps].index(s["state"]) if s["state"] in ("requested", "starting") else 0
    track = "".join(f'<li class="{"done" if i < at else "now" if i == at else ""}">'
                    f'{icon("check") if i < at else icon("dot")}{label}</li>'
                    for i, (_, label) in enumerate(steps))
    return (f'<div class="launch"><div class="ring" aria-hidden="true"></div>'
            f'<p class="eyebrow">Slot s{int(s["slot"])} · {e(s["state"])}</p>'
            f'<h1>Starting {session_what(s)} on the Forge…</h1><ol class="track">{track}</ol>'
            f'<p class="dim">This page refreshes itself, and shows the game when it\'s live.</p>'
            f'<div class="note">{icon("mic")}<div>{MIC}</div></div>{end_form(sid)}</div>')


# What the stream may ask the browser for, inside its frame: sound, a full screen, a gamepad, the
# clipboard, the keyboard's layout, and the microphone its side menu switches on.
STREAM_ALLOW = "autoplay; fullscreen; gamepad; microphone; clipboard-read; clipboard-write; keyboard-map; screen-wake-lock"


def player_page(s, sid, idle_minutes, cap_hours, mr_title=None):
    """A running session: the stream fills the window, over a bar of the studio's own with the
    ways out. Leaving keeps the session; End ends it and shows what was recorded. Everything in
    the bar is a link or a form; the script adds the full screen and the running time.

    The frame comes first and starts at the window's top left corner; nothing may sit above it
    or to its left. Chromium gives a frame its raw pointer updates (pointerrawupdate) measured
    from the window, not from the frame, and the stream's client steers the game's pointer by
    them: with the bar above the frame the pointer sat a bar's height low and jumped at every
    press, so a slider couldn't be dragged."""
    slot = int(s["slot"])
    stream = f"/play/s{slot}/"
    work = f'/g/{e(s["game"])}/' + (f'mr/{int(s["mr_iid"])}' if s["mr_iid"] else f'r/{e(s["revision"])}')
    name = f'!{int(s["mr_iid"])} {e(mr_title or "")}'.strip() if s["mr_iid"] else "no MR"
    since = when(s["live_at"] or s["at"])
    ends = when(s["at"]) + dt.timedelta(hours=cap_hours)
    return (f'<iframe class="stream" name="stream" data-sid="{e(sid)}" title="{e(s["game"])}, streamed from the Forge" '
            f'src="{stream}" allow="{STREAM_ALLOW}" allowfullscreen></iframe>'
            f'<footer class="gamebar"><a class="btn sm leave" href="/" title="Back to the studio. The session keeps running: '
            f'come back to it from any page, or end it there.">{icon("back")}{LOGO}<span>Studio</span></a>'
            f'<div class="np">{game_tile(s["game"])}<div class="t"><strong>{e(s["game"])}</strong>{e(opened_text(s))} '
            f'<a href="{work}" title="This build&#39;s page. The session keeps running.">{name}</a> {rev(s["revision"])}</div></div>'
            f'<span class="livechip" title="It ends after {int(idle_minutes)} minutes with nobody watching, and {cap_hours:g} '
            f'hours after it started."><span class="lamp"></span>live · s{slot}'
            f'<span class="elapsed" data-since="{e(since.isoformat())}" data-ends="{e(ends.isoformat())}"> · since '
            f'{here(since):%H:%M}</span></span>'
            f'<span class="recnote" title="Recorded: the game&#39;s screen and sound. Your voice too, once you turn the '
            f'microphone on in the stream&#39;s side menu; it&#39;s off until you do.">{icon("film")}<span>recorded</span>'
            f'<span class="mic">{icon("mic")}mic: in the stream&#39;s side menu</span></span>'
            f'<span class="grow"></span>'
            f'<a class="btn sm" href="{stream}" target="stream" title="Load the stream again. The game keeps its place.">'
            f'{icon("again")}<span>Reload</span></a>'
            f'<button class="btn sm" type="button" data-act="full" hidden title="The game fills the screen. Esc comes back; '
            f'F11 fills the screen too, and leaves Esc to the game.">{icon("full")}<span>Full screen</span></button>'
            f'{end_form(sid, "End<span> session</span>", "btn sm end")}</footer>')


def said_list(s, sid, lines, shift):
    """What the player said, each line a link to its moment in the recording. The words came
    from a speech model on the Forge, so they're shown as text and nothing more."""
    out = []
    for ln in lines[:2000]:
        at = ln["from"] + shift if shift is not None else None
        if at is not None and -2 <= at <= (s["recording_seconds"] or 0) and s["recording"]:
            t = max(int(at), 0)
            mark = f'<a class="at" href="/s/{e(sid)}?t={t}" data-t="{t}">{clock(max(at, 0))}</a>'
        else:
            mark = f'<span class="at dim">{clock(ln["from"])}</span>'
        out.append(f"<li>{mark}<span>{e(ln['text'])}</span></li>")
    more = f'<p class="dim">The first 2000 of {len(lines)} lines.</p>' if len(lines) > 2000 else ""
    return f'<ol class="lines">{"".join(out)}</ol>{more}'


def events_list(s, sid, events, shift):
    """The kit's timeline, each event a link to its moment in the recording when the timeline
    says when the player started."""
    out = []
    for ev in events[:1000]:
        at = ev["t"] + shift if shift is not None else None
        if at is not None and 0 <= at <= (s["recording_seconds"] or 0):
            mark = f'<a class="at" href="/s/{e(sid)}?t={int(at)}" data-t="{int(at)}">{clock(at)}</a>'
        else:
            mark = f'<span class="at dim">{clock(ev["t"])} in</span>'
        detail = " · ".join(f"{e(k)}: {e(v)}" for k, v in ev["fields"].items())
        out.append(f'<li>{mark}<span><b>{e(ev["kind"])}</b>{f" <span class=dim>{detail}</span>" if detail else ""}</span></li>')
    more = f'<p class="dim">The first 1000 of {len(events)} events.</p>' if len(events) > 1000 else ""
    return f'<ol class="lines">{"".join(out)}</ol>{more}'


def tweaks_table(tweaks):
    """The numbers the player tuned on the Stage, as the Forge collected them."""
    try:
        t = json.loads(tweaks) if tweaks else None
    except ValueError:
        t = None
    rows = []
    for a in (t or {}).get("assets", []):
        for c in a.get("changes", []):
            rows.append(f'<tr><td>{e(a["id"])}</td><td><code>{e(c["name"])}</code></td><td class="num">{e(c["from"])}</td>'
                        f'<td class="num"><b>{e(c["to"])}</b></td></tr>')
    if not rows:
        return ""
    return ('<table class="list"><thead><tr><th>Asset</th><th>Number</th><th>Was</th><th>Set to</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def marks(s, sid, lines, said_shift, events, events_shift):
    """The recording's length as a strip: where the player talked, and where the game's
    events fell. Each mark is a link to its moment."""
    total = s["recording_seconds"] or 0
    if not s["recording"] or total <= 0:
        return ""
    lanes = []
    if lines and said_shift is not None:
        segs = []
        for ln in lines[:600]:
            a, b = ln["from"] + said_shift, ln["to"] + said_shift
            if b < 0 or a > total:
                continue
            a, b = max(a, 0), min(b, total)
            segs.append(f'<a href="/s/{e(sid)}?t={int(a)}" data-t="{int(a)}" style="left:{a / total * 100:.2f}%;'
                        f'width:{max((b - a) / total * 100, .4):.2f}%" title="{clock(a)} “{e(ln["text"][:120])}”"></a>')
        if segs:
            lanes.append(f'<div class="lane said"><span class="name">{icon("talk")}Said</span>'
                         f'<div class="bar">{"".join(segs)}</div></div>')
    if events and events_shift is not None:
        ticks = []
        for ev in events[:600]:
            a = ev["t"] + events_shift
            if 0 <= a <= total:
                ticks.append(f'<a href="/s/{e(sid)}?t={int(a)}" data-t="{int(a)}" style="left:{a / total * 100:.2f}%" '
                             f'title="{clock(a)} {e(ev["kind"])}"></a>')
        if ticks:
            lanes.append(f'<div class="lane events"><span class="name">{icon("spark")}Events</span>'
                         f'<div class="bar">{"".join(ticks)}</div></div>')
    if not lanes:
        return ""
    return (f'<div class="marks" aria-label="The recording, start to end">{"".join(lanes)}'
            f'<div class="scale"><span>0:00</span><span>{clock(total / 2)}</span><span>{clock(total)}</span></div></div>')


def ended_page(sh, s, sid, start, lines, said_shift, said_note, events, events_shift, wait, keep_days, mr_title=None,
               again=None):
    """An ended session: its recording, what was said, what happened, what was tuned.
    start: where ?t= asks the recording to begin. wait: the recording is still on its way.
    again: the build's number while the depot still has it, for playing it once more."""
    mine = s["person"] == sh.person
    err = f'<pre class="err">{e(s["error"])}</pre>' if s["error"] and mine else ""
    where = [("Sessions", "/sessions"), (e(s["game"]), f'/g/{e(s["game"])}')]
    if s["mr_iid"]:
        where.append((f'!{int(s["mr_iid"])}', f'/g/{e(s["game"])}/mr/{int(s["mr_iid"])}'))
    where.append(("session", None))
    work_of = f'!{int(s["mr_iid"])} {e(mr_title)} · ' if s["mr_iid"] and mr_title else ""
    head = (crumbs(*where) + f'<div class="hero slim">{game_tile(s["game"], big=True)}<div>'
            f'<p class="eyebrow">Session ended · {e(s["end_reason"])}</p><h1>{session_what(s)}: session ended</h1>'
            f'<p class="meta">{work_of}Played by {person(s["person"])} {ago(s["at"])} · watched {span(s["viewer_seconds"])}'
            f"{session_badges(s)}</p></div></div>{err}")
    if s["recording"]:
        src = f"/s/{e(sid)}/recording.mp4" + (f"#t={start}" if start else "")
        voice = (f' and {e(s["person"])}&#39;s voice (their microphone was on; '
                 f'<a href="/s/{e(sid)}/voice.ogg">the voice alone</a>)' if s["voice"] else "")
        screen = (f'<video controls preload="metadata"{" autoplay" if start else ""} src="{src}"></video>'
                  f'{marks(s, sid, lines, said_shift, events, events_shift)}'
                  f'<p class="dim">{clock(s["recording_seconds"])} of the game&#39;s screen and sound{voice}. '
                  f"Kept {int(keep_days)} days from the session.</p>")
    elif wait:
        screen = (f'<div class="nofilm">{icon("film")}<p>The recording is on its way from the Forge. '
                  "This page refreshes itself.</p></div>")
    else:
        why = ": " + e(s["files_note"]) if s["files_note"] else "."
        screen = f'<div class="nofilm">{icon("film")}<p>No recording{why}</p></div>'
    panels = []
    if lines:
        panels.append(("said", f'What {e(s["person"])} said', "talk",
                       '<p class="dim">Written by a speech model on the Forge, so expect some misheard words. '
                       "A time jumps to that moment.</p>" + said_list(s, sid, lines, said_shift)))
    elif said_note:
        panels.append(("said", f'What {e(s["person"])} said', "talk", f'<p class="dim">{said_note}</p>'))
    if events:
        panels.append(("events", "What happened", "spark", events_list(s, sid, events, events_shift)))
    tuned = tweaks_table(s["tweaks"])
    if tuned:
        panels.append(("tuned", "Tuned on the Stage", "sliders", tuned))
    side = "".join(f'<section class="panel" id="{pid}"><h2>{icon(ic)}{name}</h2>{body}</section>'
                   for pid, name, ic, body in panels)
    links = [play_form(again, s["open_target"] or "game", "Play again" if mine else "Play this build", "btn sm go")] if again else []
    links.append(f'<a class="btn sm" href="/g/{e(s["game"])}/r/{e(s["revision"])}">{icon("cube")}Back to the build</a>')
    if s["log"]:
        links.append(f'<a class="btn sm" href="/s/{e(sid)}/player.log">{icon("file")}The player log</a>')
    return (head + f'<div class="theater{"" if side else " alone"}">'
                   f'<div class="screen">{screen}<div class="row">{"".join(links)}</div></div>'
            f'{f"<aside>{side}</aside>" if side else ""}</div>')


# --- one prototype -----------------------------------------------------------------------------

def prototype_page(sh, game, issue, p, versions, tune, keep_days):
    url = out_link(p["issue_url"])
    where = f'<a href="{e(url)}">issue #{issue}</a>' if url else f"issue #{issue}"
    vers = "".join(
        f'<li{" class=on" if x["version"] == p["version"] else ""}>'
        + (f"<b>v{x['version']}</b>" if x["version"] == p["version"]
           else f'<a href="/p/{e(game)}/{issue}?v={x["version"]}">v{x["version"]}</a>')
        + f' <span class="dim">{age(x["at"])}{" · " + e(x["made_with"]) if x["made_with"] else ""}</span></li>'
        for x in versions)
    note = f'<pre class="note">{e(p["note"])}</pre>' if p["note"] else ""
    head = (crumbs(("Prototypes", "/prototypes"), (e(game), f"/g/{e(game)}"), (f"#{issue}", None))
            + f'<div class="hero slim">{game_tile(game, big=True)}<div>'
              f'<p class="eyebrow">{e(game)} prototype · v{int(p["version"])}</p>'
            f'<h1>{e(game)} prototype: {e(p["title"])}</h1>'
            f'<p class="lede">{where} · from '
            f'cell-{e(p["owner"])}{" · written by " + e(p["made_with"]) if p["made_with"] else ""} · '
            f'{rev(p["revision"])} · {size(p["bytes"])}</p></div></div>')
    frame = (f'<iframe class="proto" sandbox="allow-scripts allow-pointer-lock" allowfullscreen '
             f'referrerpolicy="no-referrer" src="/p/{e(game)}/{issue}/v{p["version"]}/frame{"#" + tune if tune else ""}" '
             f'title="{e(p["title"])}"></iframe>')
    form = (f'<form method="get" action="/p/{e(game)}/{issue}" class="tune">'
            f'<input type="hidden" name="v" value="{p["version"]}">'
            f'<input name="k" value="{e(tune)}" placeholder="a tuning, e.g. speed=7,jump=9.5" size="48" aria-label="A tuning"> '
            f'<button class="btn sm">{icon("sliders")}Load this tuning</button> '
            f'<span class="dim">The link then carries it.</span></form>')
    about = ('<p class="dim">Click inside it to play. A sketch of one mechanic, written by an agent to try an idea: '
             "it is not the game, and it is shut in its frame, where it can reach nothing. "
             f"Kept {int(keep_days)} days from its newest version.</p>")
    side = (f'<section class="panel"><h2>{icon("clock")}Versions</h2><ol class="vers">{vers}</ol></section>'
            + (f'<section class="panel"><h2>{icon("file")}The agent\'s note</h2>{note}</section>' if note else ""))
    return head + f'<div class="theater"><div class="screen">{frame}{form}{about}</div><aside>{side}</aside></div>'


# --- when there's nothing to show --------------------------------------------------------------

def oops(title, text="", code=404):
    return (f'<div class="launch oops"><p class="eyebrow">{int(code)}</p>'
            f'<h1>{title}</h1>{f"<p class=dim>{text}</p>" if text else ""}'
            f'<p><a class="btn" href="/">{icon("pulse")}To the overview</a></p></div>')
