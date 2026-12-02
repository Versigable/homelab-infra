# Renovate (LXC 122 on phoenix)

Opens one monthly MR with every minor/patch image update in this repo (`renovate.json`);
majors wait on the dependency-dashboard issue. A human merges. Built by `iac/` (Terraform
guest `renovate`, play "Renovate host platform"); the job is `.gitlab-ci.yml` `renovate`,
which runs `scripts/run.sh` from a pipeline schedule on main (every Monday 03:00
America/Denver, cron `0 3 * * 1`; the script only runs Renovate on the first Monday,
or any Monday with the schedule variable `RENOVATE_FORCE=1`).

## Token

`/etc/renovate/token` in the LXC: the renovate-bot project access token
(`[token] GitLab · renovate-bot`, field `value`, expires 2027-11-17), owner root, group
gitlab-runner, mode 0640, directory 0750. Not in git and not a CI variable. To place or
rotate it, from a machine with `labsecret` and SSH to phoenix:

    labsecret run -f T="[token] GitLab · renovate-bot#value" -- bash -c \
      'ssh phoenix-agent "sudo -n pct exec 122 -- sh -c \"umask 077; tr -d \\\"\\\\n\\\" > /etc/renovate/token.new && chgrp gitlab-runner /etc/renovate/token.new && chmod 0640 /etc/renovate/token.new && mv /etc/renovate/token.new /etc/renovate/token\"" < "$T"'

A rebuilt LXC needs this step again (`install -d -m 0750 -o root -g gitlab-runner /etc/renovate` first).
