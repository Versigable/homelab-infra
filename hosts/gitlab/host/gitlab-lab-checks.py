#!/usr/bin/env python3
"""gitlab-lab-checks: daily checks GitLab can't alert on by itself (2026-12-02).

1. Access tokens (personal, project/group bot, deploy, runner) that expire within
   30 days. GitLab only warns about those by email, and its email is off.
2. logrotate configs that are group/other writable. Omnibus logrotate then ignores
   them and the logs grow forever: on 2026-12-02 they had reached 36 GB, because a
   default ACL (group devops, from devops-grant.sh) made the files 0664.

Each problem is posted to Alertmanager (warning: Discord + email) and lasts 26 h,
so a daily run keeps it firing and it clears a day after the problem is gone.
A failing check posts GitLabLabChecksError instead of failing quietly.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request

AM = "http://10.1.0.5:9093/api/v2/alerts"
LOGROTATE = "/home/gitlab/gitlab-hub/data/logrotate"
DAYS = 30

RUBY = f"""
cut = {DAYS}.days.from_now
out = ->(kind, owner, name, at) {{ puts({{kind: kind, owner: owner, name: name, expires: at.to_date.to_s}}.to_json) }}
PersonalAccessToken.active.where("expires_at < ?", cut).includes(:user).find_each do |t|
  out.call(t.user.bot? ? "bot" : "personal", t.user.username, t.name, t.expires_at)
end
DeployToken.active.where("expires_at < ?", cut).find_each {{ |t| out.call("deploy", t.username, t.name, t.expires_at) }}
Ci::Runner.where("token_expires_at < ?", cut).find_each {{ |r| out.call("runner", r.description, "runner #{{r.id}}", r.token_expires_at) }}
"""


def alert(name, key, summary, description, now):
    return {"labels": {"alertname": name, "severity": "warning", "service": "gitlab", "instance": "gitlab", "item": key},
            "annotations": {"summary": summary, "description": description},
            "startsAt": now.isoformat(), "endsAt": (now + dt.timedelta(hours=26)).isoformat()}


def tokens():
    r = subprocess.run(["docker", "exec", "-i", "gitlab", "sh", "-c",
                        "f=$(mktemp --suffix=.rb); cat > $f; chmod 0644 $f; gitlab-rails runner $f; rc=$?; rm -f $f; exit $rc"],
                       input=RUBY, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"gitlab-rails runner exit {r.returncode}: {r.stderr.strip()[-300:]}")
    return [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]


def writable_logrotate():
    bad = []
    for root, _, files in os.walk(LOGROTATE):
        for f in files:
            p = os.path.join(root, f)
            if os.stat(p).st_mode & 0o022:
                bad.append(p)
    return bad


def main():
    now = dt.datetime.now(dt.timezone.utc)
    alerts = []
    try:
        for t in tokens():
            key = f"{t['kind']}:{t['owner']}/{t['name']}"
            alerts.append(alert(
                "GitLabTokenExpiring", key,
                f"GitLab {t['kind']} token {t['owner']}/{t['name']} expires {t['expires']}",
                "Rotate it before then and update wherever it is used (Bitwarden item, CI variable or "
                "service). GitLab's own warning is email-only, and email is off.", now))
        bad = writable_logrotate()
        if bad:
            alerts.append(alert(
                "GitLabLogrotateBroken", "logrotate",
                f"GitLab logrotate ignores {len(bad)} group/other-writable config(s)",
                "Omnibus logrotate skips writable configs, so GitLab's logs stop rotating. On LXC 102: "
                f"setfacl -R -b {LOGROTATE} && chmod 0644 {LOGROTATE}/logrotate.d/* "
                "(see hosts/gitlab/host/README.md).", now))
    except Exception as e:  # report, don't fail quietly
        alerts = [alert("GitLabLabChecksError", "error", "gitlab-lab-checks failed on LXC 102",
                        f"{type(e).__name__}: {e}"[:500], now)]
    for a in alerts:
        print(a["labels"]["alertname"], a["labels"]["item"])
    if alerts:
        req = urllib.request.Request(AM, json.dumps(alerts).encode(), {"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
    print(f"posted {len(alerts)} alert(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
