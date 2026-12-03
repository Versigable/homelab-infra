#!/usr/bin/env python3
"""appliance-versions exporter: are the hand-updated appliances behind?

Serves Prometheus metrics on :9470/metrics. Appliances that the Tuesday
update window never touches (they're updated by hand) report their installed
version here next to the newest release, so the updates-overdue alerts can
remind someone when an update has waited too long. Plan: vault
1-Projects/update-cadence, section 4 (appliances and majors).

Checks run in a background thread every CHECK_INTERVAL seconds (default 6 h).
A scrape only reads the last results: scrapes are instant, and the appliance
and the upstream sites see four requests a day.

pfSense (wolverine's router, VM 300), through the pfrest REST API with a
read-only key (pfSense user `monitoring`; GET on system/version,
system/restapi/version and system/packages, nothing else):
  base         installed CE version vs the newest CE on Netgate's
               release-notes index (there is no machine-readable feed)
  restapi      the pfrest package: installed vs its newest release for this
               pfSense version (pfrest asks GitHub itself)
  pkg/<name>   Netgate packages with an update
  appliance_upgrade_api_ready: does pfrest have a build for the newest CE yet?
  pfSense removes pfrest on every upgrade, so "upgrade" means "reinstall
  pfrest for the new version"; without a build the API is gone until one
  ships.

The webConfigurator's certificate is self-signed: the connection is pinned to
its SHA-256 (PFSENSE_CERT_SHA256) instead of trusted. Upstream sites use
normal certificate checks. The API key is read from PFSENSE_KEY_FILE and is
never logged; errors log the source, HTTP status and pfrest's response_id.
"""
import hashlib, http.client, json, os, re, ssl, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("APPLIANCE_VERSIONS_PORT", "9470"))
CHECK_INTERVAL = int(os.environ.get("CHECK_INTERVAL", str(6 * 3600)))
PFSENSE_HOST = os.environ.get("PFSENSE_HOST", "10.1.0.1")
PFSENSE_PIN = os.environ.get("PFSENSE_CERT_SHA256", "").lower().replace(":", "")
PFSENSE_KEY_FILE = os.environ.get("PFSENSE_KEY_FILE", "/run/secrets/appliance-versions/pfsense_key")
NETGATE_RELEASES = "https://docs.netgate.com/pfsense/en/latest/releases/index.html"
PFREST_RELEASES = "https://api.github.com/repos/pfrest/pfSense-pkg-RESTAPI/releases?per_page=10"
UA = "homelab-appliance-versions/1"

# CE release-note pages: 2-9-0.html, or Plus+CE pairs like 26-07-2_2-9-2.html.
CE_PAGE = re.compile(r'href="(?:[^"/]*/)*(?:\d{2}-\d{2}(?:-\d+)?_)?(2-\d+-\d+)\.html"')

_lock = threading.Lock()
_lines = []  # last rendered metric lines


def log(msg):
    print(time.strftime("%Y-%m-%dT%H:%M:%S ") + msg, file=sys.stdout, flush=True)


def vtuple(v):
    """'v2.11.0' / '2.8.1-RELEASE' / '2.9.2' -> (2, 11, 0); unparseable -> None."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def esc(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def labels(**kw):
    return ",".join('%s="%s"' % (k, esc(v)) for k, v in kw.items())


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- pfSense

def pfsense_get(path, key, timeout=60):
    """GET a pfrest endpoint over the pinned connection; returns `data`."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # checked against the pin below, before sending the key
    conn = http.client.HTTPSConnection(PFSENSE_HOST, 443, context=ctx, timeout=timeout)
    try:
        conn.connect()
        got = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
        if not PFSENSE_PIN or got != PFSENSE_PIN:
            raise SourceError("certificate pin mismatch (now %s)" % got)
        conn.request("GET", path, headers={"X-API-Key": key, "Accept": "application/json", "User-Agent": UA})
        r = conn.getresponse()
        body = r.read()
    finally:
        conn.close()
    try:
        doc = json.loads(body)
    except ValueError:
        raise SourceError("%s: HTTP %d, not JSON" % (path, r.status))
    if r.status != 200:
        raise SourceError("%s: HTTP %d %s" % (path, r.status, doc.get("response_id", "")))
    return doc.get("data")


def read_key():
    with open(PFSENSE_KEY_FILE) as f:
        key = f.read().strip()
    if not key:
        raise SourceError("empty key file")
    return key


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def newest_ce():
    """Newest pfSense CE version listed on Netgate's release-notes index."""
    page = http_get(NETGATE_RELEASES).decode("utf-8", "replace")
    found = {tuple(int(x) for x in m.split("-")[0:3]) for m in CE_PAGE.findall(page)}
    if not found:
        raise SourceError("no CE release pages found (layout change?)")
    return max(found)


def pfrest_build_for(ce):
    """(release tag, True) if a recent pfrest release ships a package for CE `ce`."""
    want = "pfSense-%s-pkg-RESTAPI.pkg" % ".".join(map(str, ce))
    releases = json.loads(http_get(PFREST_RELEASES))
    if not isinstance(releases, list):
        raise SourceError("unexpected GitHub reply")
    for rel in releases:  # newest first
        if rel.get("draft") or rel.get("prerelease"):
            continue
        if any(a.get("name") == want for a in rel.get("assets", [])):
            return rel.get("tag_name", ""), True
    return "", False


def check_pfsense():
    out, ok = [], {}
    app = "pfsense"

    installed = None
    try:
        key = read_key()
        ver = pfsense_get("/api/v2/system/version", key) or {}
        installed = vtuple(ver.get("base") or ver.get("version"))
        if not installed:
            raise SourceError("system/version: no version in reply")
        api = pfsense_get("/api/v2/system/restapi/version", key) or {}
        pkgs = pfsense_get("/api/v2/system/packages", key) or []
        ok["pfsense-api"] = 1
    except Exception as e:
        ok["pfsense-api"] = 0
        log("pfsense-api: %s: %s" % (type(e).__name__, e))
        api, pkgs = None, None

    latest = None
    try:
        latest = newest_ce()
        ok["netgate-releases"] = 1
    except Exception as e:
        ok["netgate-releases"] = 0
        log("netgate-releases: %s: %s" % (type(e).__name__, e))

    if installed and latest:
        inst_s, latest_s = ".".join(map(str, installed)), ".".join(map(str, latest))
        out.append(("appliance_version_info", labels(appliance=app, component="base", installed=inst_s, latest=latest_s), 1))
        out.append(("appliance_update_available", labels(appliance=app, component="base"), int(latest > installed)))

    if latest:
        try:
            tag, ready = pfrest_build_for(latest)
            ok["pfrest-releases"] = 1
            out.append(("appliance_upgrade_api_ready",
                        labels(appliance=app, target=".".join(map(str, latest)), restapi_release=tag), int(ready)))
        except Exception as e:
            ok["pfrest-releases"] = 0
            log("pfrest-releases: %s: %s" % (type(e).__name__, e))

    if api:
        cur, new = api.get("current_version", ""), api.get("latest_version") or api.get("current_version", "")
        out.append(("appliance_version_info", labels(appliance=app, component="restapi", installed=cur, latest=new), 1))
        out.append(("appliance_update_available", labels(appliance=app, component="restapi"),
                    int(bool(api.get("update_available")))))

    for p in pkgs or []:
        name = p.get("name") or p.get("shortname")
        if not name or name == "pfSense-pkg-RESTAPI":  # pfrest is the restapi component
            continue
        comp = "pkg/" + name
        out.append(("appliance_version_info", labels(appliance=app, component=comp,
                    installed=p.get("installed_version", ""), latest=p.get("latest_version") or ""), 1))
        out.append(("appliance_update_available", labels(appliance=app, component=comp),
                    int(bool(p.get("update_available")))))

    for src, v in ok.items():
        out.append(("appliance_check_success", labels(appliance=app, source=src), v))
    return out


# ---------------------------------------------------------------- loop + HTTP

HELP = {
    "appliance_version_info": "Installed and newest version (labels); always 1.",
    "appliance_update_available": "1 if a newer release than the installed one exists.",
    "appliance_upgrade_api_ready": "pfSense: 1 if pfrest has a package for the newest CE (target).",
    "appliance_check_success": "1 if the last check of this source worked.",
    "appliance_check_last_run_timestamp_seconds": "When the last check finished.",
    "appliance_check_duration_seconds": "How long the last check took.",
}


def run_checks():
    t0 = time.time()
    samples = []
    try:
        samples += check_pfsense()
    except Exception as e:  # a bug here must not kill the loop
        log("check_pfsense crashed: %s: %s" % (type(e).__name__, e))
    samples.append(("appliance_check_last_run_timestamp_seconds", labels(appliance="pfsense"), int(time.time())))
    samples.append(("appliance_check_duration_seconds", labels(appliance="pfsense"), round(time.time() - t0, 3)))
    lines = []
    for name in HELP:
        rows = [s for s in samples if s[0] == name]
        if rows:
            lines += ["# HELP %s %s" % (name, HELP[name]), "# TYPE %s gauge" % name]
            lines += ["%s{%s} %s" % (n, l, v) for n, l, v in rows]
    with _lock:
        _lines[:] = lines
    log("checked in %.1fs: %s" % (time.time() - t0, ", ".join(
        "%s=%s" % (l.split('source="')[1].rstrip('"'), v) for n, l, v in samples if n == "appliance_check_success")))


def loop():
    while True:
        run_checks()
        time.sleep(CHECK_INTERVAL)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] == "/metrics":
            with _lock:
                body = ("\n".join(_lines) + "\n").encode()
            code, ctype = 200, "text/plain; version=0.0.4"
        elif self.path == "/healthz":
            body, code, ctype = b"ok\n", 200, "text/plain"
        else:
            body, code, ctype = b"not found\n", 404, "text/plain"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # no per-request logs
        pass


if __name__ == "__main__":
    if "--once" in sys.argv:  # local test: one check, print the metrics
        run_checks()
        print("\n".join(_lines))
        sys.exit(0)
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
