# Catch Odd Ones Out

Finds the skills, plugins and MCP servers that are cluttering up your Claude.

The report starts with a short summary. This is a real one:

```
AT A GLANCE
  Installed:             71
  Not used:              29 (about 3,636 tokens of descriptions)
  Look-alikes:           1
  Serious warning signs: 0
  Consider removing:     plugin: video-shotcraft
```

It asks before it changes anything, and you can undo it. Free, and not made by Anthropic.

## Try it once, without installing

Paste this into Claude Code on your computer:

```
Download https://github.com/prashantsyyk-beep/catch-odd-ones-out into a temporary folder, run its scan.py, and tell me what's cluttering up my Claude. Don't change anything.
```

It has to be Claude Code, because the report reads files on your computer. The Claude
website and phone app can't do that.

## Install it in Claude Code

Type these two lines in Claude Code, one at a time:

```
/plugin marketplace add prashantsyyk-beep/catch-odd-ones-out
/plugin install catch-odd-ones-out@odd-ones-out
```

Start a new chat, then ask: "What's cluttering up my Claude?"

You need [Python](https://www.python.org/downloads/) 3.9 or newer. On Windows, type
`python` instead of `python3` in the commands below.

## Run it yourself in a terminal

Download this repo and open a terminal in its folder:

```bash
python3 scan.py
```

It needs Python 3 and nothing else. The report only reads files on your
computer: it changes nothing and sends nothing over the internet.

Options:

- `python3 scan.py --project ~/my-app` also looks inside one project
- `python3 scan.py --json` prints the raw data

## Clean up

Try it on fake skills first:

```bash
python3 practice.py
```

Then on your real setup:

- `python3 cleanup.py` goes through what the report suggests removing
- `python3 cleanup.py NAME` picks something yourself, using its name in the report
- `python3 cleanup.py --undo` puts the last cleanup back (run it again to go further back)

It asks about each item, and only `y` means yes. Nothing is deleted: things you
added move to `~/.catch-odd-ones-out/backups`, and command-line plugins are
switched off in `~/.claude/settings.json`. Plugins managed by the Claude desktop
app and MCP servers you set up yourself are left alone.

## Test it

```bash
python3 tests.py
```

It should end with `OK`. The tests never touch your real Claude setup.

## Roadmap

- [x] Step 1: inventory (what is installed, and what it costs)
- [x] Step 2: usage (what you have actually used, and when)
- [x] Step 3: flag unused, duplicate and risky items
- [x] Step 4: clean up, with your approval for each change, a backup and undo

## Files

- `scan.py` finds what is installed and prints the report
- `usage.py` counts how often each thing was used
- `checks.py` flags unused, duplicate and risky items, and suggests what to do
- `cleanup.py` makes changes, with your OK, and can undo them
- `practice.py` runs the cleanup on fake skills
- `tests.py` checks that everything works, using pretend home folders
- `skills/` tells Claude how to use the scripts
- `.claude-plugin/` makes this installable as a plugin

## Privacy

To count uses, it reads Claude's chat logs in `~/.claude/projects`. It keeps only
names, counts and dates, never what was said.

## Limits

- Risk checks look for known warning signs in text files up to 2 MB. They can
  raise false alarms, and they can miss things. No flag doesn't mean it's safe.
- MCP servers are checked for use only, not for risk.
- Duplicates are found by comparing names and descriptions, not the code.
- Claude deletes old chat logs, so older use may be missing.
- Use in Cowork, on other devices or on the claude.ai website is not counted.
- It needs more than 7 days of chat history before it calls anything unused.
- "(new)" means a file arrived or was updated in the last 7 days.
- Token numbers are estimates. They use 3 characters per token, based on token
  counts Claude logged for skill text (about 2.9 on Opus 5.5). Other models differ.
- The length of Claude's skill list is measured from its own logs. Claude limits that list, so removing
  things may leave room for fuller descriptions instead of making it smaller.
- MCP server costs show as "unknown".
- Connectors from a claude.ai account and Claude's built-in skills are not listed.
- Desktop app plugins have only been checked on a Mac.

## Licence

MIT. See [LICENSE](LICENSE).
