# studio-desk

The studio desk's GitLab tool: an MCP server for your own Claude Code. Started in your studio brain, your desk agent can read what's going on in the studio's games, file issues from what you shaped together, comment, open doc MRs (the brief) and, when you say so, submit work to your cell.

It acts as your **desk account** (MetaVersig's `mv-agent`, Kannis's `kannis-desk-agent`), or as your agent token if you give it that (a bot, like Kannis's Tron), never as you. Your cell takes `agent-request` from your desk account as your own approval.

| Your desk agent can | Asks you first? |
|---|---|
| read: `games`, `status`, `issue`, `mr`, `search` | no |
| draft: `file_issue`, `edit_issue`, `comment`, `open_doc_mr` (any file but hidden ones) | no |
| start or cancel work: `submit`, `stop` | **yes**, unless you allow them (move them to `"allow"` in `.claude/settings.local.json`) |

It can't merge, approve or delete. Merging is always your click. An MR it opens gets no gates and no build: those come from a job on your cell.

Whatever the agent asks, the tool refuses:
- GitLab quick actions that change labels, merge, approve, rebase, clone or move (other lines starting with `/` are fine);
- `agent-*` and `vendor:*` labels outside submit and stop;
- hidden files and folders, anywhere (files outside the studio brain are fine by absolute path);
- projects outside `studio/`.

## Install

You need Python 3.9 or newer and Claude Code, on Windows, macOS or Linux. Your desk token comes from MetaVersig.

1. Put `studio_desk.py` in `~/.config/studio-desk/` (on Windows: `C:\Users\<you>\.config\studio-desk\`).
2. In a terminal, go to your studio brain folder and run:
   ```
   python3 ~/.config/studio-desk/studio_desk.py setup
   ```
   On Windows: `python %USERPROFILE%\.config\studio-desk\studio_desk.py setup`.

   It does three things:
   - asks for your desk token and saves it in `~/.config/studio-desk/token`;
   - registers the tool with Claude Code for that folder only;
   - sets the permissions, so submit and stop ask first (you can allow them instead).
3. Start Claude Code in the studio brain.

`python3 studio_desk.py check` shows whose token it is and which games it reaches.

## Changes

This copy is published from homelab-infra (`iac/studio/desk`). Changes go there, by MR.
