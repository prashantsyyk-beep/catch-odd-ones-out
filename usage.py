"""Catch Odd Ones Out - step 2: what have you actually used?

Reads Claude's own chat logs on this computer and counts how often each skill,
command, agent and MCP server was used. It keeps only names, counts and dates,
never what was said in a chat. Like scan.py, it only READS files.
"""
import json
import re
from datetime import datetime

LOG_TIME = re.compile(r'"timestamp":\s*"(\d{4}-\d\d-\d\dT[^"]+)"')
COMMAND = re.compile(r"<command-name>/?([^<\s]+)</command-name>")


def to_date(value):
    """Turn a log time (text, or milliseconds) into a local date."""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000).date().isoformat()
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return moment.astimezone().date().isoformat()
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None


def tidy_server(name):
    """Claude writes server names in tool names with odd characters as '_'."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def events_in(entry):
    """Yield (unique id, kind, name) for each use found in one log line."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use":
            tool = str(block.get("name"))
            given = block.get("input") if isinstance(block.get("input"), dict) else {}
            if tool == "Skill" and given.get("skill"):
                yield block.get("id"), "skill", str(given["skill"]).lstrip("/")
            elif tool in ("Agent", "Task") and given.get("subagent_type"):
                yield block.get("id"), "agent", str(given["subagent_type"])
            elif tool == "Read" and str(given.get("file_path")).endswith(("/SKILL.md", "\\SKILL.md")):
                # Claude sometimes opens a skill's file directly
                yield block.get("id"), "file", str(given["file_path"])
            elif tool.startswith("mcp__"):
                yield block.get("id"), "mcp server", tool[5:].rsplit("__", 1)[0]
        elif block.get("type") == "text" and entry.get("type") == "user":
            # You typed a slash command, such as /landing-page
            text = str(block.get("text")).lstrip()
            match = COMMAND.search(text) if text.startswith("<command-") else None
            if match:
                yield (entry.get("timestamp"), match.group(1)), "skill", match.group(1)


def read_listing(entry):
    """Claude logs the exact skill list it loads. Returns its size, or None."""
    data = entry.get("attachment")
    if not isinstance(data, dict) or data.get("type") != "skill_listing":
        return None
    text, names = data.get("content"), data.get("names")
    # Later, partial updates to the list are not the whole list
    if not data.get("isInitial") or not isinstance(text, str) or not isinstance(names, list):
        return None
    return {"time": str(entry.get("timestamp")), "date": to_date(entry.get("timestamp")),
            "chars": len(text), "count": len(names), "names": [str(n) for n in names],
            # One very long description is always cut, at 1,536 characters. Shorter
            # ones are only cut when the whole list is full.
            "shortened": sum(line.endswith("\u2026") and len(line) < 1530
                             for line in text.split("\n- "))}


def read_usage(claude_folder, main_config):
    """Returns (uses, date the logs start, Claude's latest skill list).

    uses looks like {(kind, name): [count, last date]}.
    """
    found, seen, first, listing = {}, set(), None, None
    for log in (claude_folder / "projects").glob("**/*.jsonl"):
        try:
            with open(log, encoding="utf-8", errors="replace") as lines:
                started = False
                for line in lines:
                    if not started:
                        match = LOG_TIME.search(line)
                        day = to_date(match.group(1)) if match else None
                        if day:
                            started, first = True, min(first or day, day)
                    # Skip lines that can't contain a use: logs can be huge
                    if ('"tool_use"' not in line and "<command-name>" not in line
                            and '"skill_listing"' not in line):
                        continue
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    new = read_listing(entry)
                    if new and new["date"] and (not listing or new["time"] > listing["time"]):
                        listing = new
                    for unique, kind, name in events_in(entry):
                        # Continued chats copy old lines, so count each id once
                        if unique in seen:
                            continue
                        seen.add(unique)
                        record = found.setdefault((kind, name), [0, None])
                        record[0] += 1
                        day = to_date(entry.get("timestamp"))
                        record[1] = max(filter(None, (record[1], day)), default=None)
        except OSError:
            continue

    # Claude also keeps its own skill counter. Old logs get deleted, so use
    # whichever number is higher. Adding them would count the same use twice.
    counter = main_config.get("skillUsage")
    for name, data in (counter if isinstance(counter, dict) else {}).items():
        count = data.get("usageCount") if isinstance(data, dict) else None
        if isinstance(count, int) and count > 0:
            record = found.setdefault(("skill", name), [0, None])
            record[0] = max(record[0], count)
            day = to_date(data.get("lastUsedAt"))
            record[1] = max(filter(None, (record[1], day)), default=None)

    return found, first, listing


def add_usage(items, found):
    """Add 'uses' and 'last_used' to every item from the inventory."""
    names = {i["name"] for i in items if i["kind"] in ("skill", "command")}
    skills = {}
    for (kind, name), (count, day) in found.items():
        if kind != "skill":
            continue
        # Someone may type /docx when the full name is anthropic-skills:docx
        if name not in names and ":" not in name:
            matches = [n for n in names if n.endswith(":" + name)]
            name = matches[0] if len(matches) == 1 else name
        old = skills.get(name, (0, None))
        skills[name] = (old[0] + count, max(filter(None, (old[1], day)), default=None))

    for item in items:
        name = item["name"]
        if item["kind"] in ("skill", "command"):
            used = skills.get(name) or found.get(("file", item["path"]))
        elif item["kind"] == "agent":
            used = found.get(("agent", name))
        else:
            if item.get("plugin"):
                name = "plugin_%s_%s" % (item["plugin"], name)
            used = found.get(("mcp server", tidy_server(name)))
        item["uses"], item["last_used"] = used or (0, None)
