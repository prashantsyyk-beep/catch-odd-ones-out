#!/usr/bin/env python3
"""Catch Odd Ones Out - the report: what is installed, and is it used?

Lists the skills, commands, agents, plugins and MCP servers that Claude has
installed on this computer, estimates how much context each one uses, and
shows how often you have used it (see usage.py) and flags the odd ones out
(see checks.py).

This script only READS files. It never changes, moves or deletes anything,
and it never sends anything over the internet.

    python3 scan.py                      show the report
    python3 scan.py --json               same data, for other programs
    python3 scan.py --project ~/my-app   also look inside one project
"""
import argparse
import json
import os
import re
import sys
import textwrap
from datetime import date, timedelta
from pathlib import Path

from checks import add_flags, suggest
from usage import add_usage, read_usage

HOME = Path.home()
# Claude lets people move its folder with this setting
CUSTOM = os.environ.get("CLAUDE_CONFIG_DIR")
CLAUDE = Path(CUSTOM).expanduser() if CUSTOM else HOME / ".claude"
MAIN_CONFIG = (CLAUDE if CUSTOM else HOME) / ".claude.json"
if sys.platform == "win32":
    APP_DATA = Path(os.environ.get("APPDATA") or HOME / "AppData/Roaming") / "Claude"
else:
    APP_DATA = HOME / "Library/Application Support/Claude"
DESKTOP = APP_DATA / "local-agent-mode-sessions"

# A token is a small chunk of text. Measured from the token counts in Claude's own
# logs (Opus 5.5), skill text is about 2.9 characters per token. Other Claude
# models differ, so every token number here is an estimate.
CHARS_PER_TOKEN = 3

# Claude cuts any single description at this many characters
MAX_DESCRIPTION = 1536

# Too new to judge: you've hardly had a chance to use it yet.
NEW_DAYS = 7

# The order suggestions are printed in, most important first
ORDER = ["REVIEW", "CONSIDER REMOVING", "KEEP FOR NOW", "KEEP", "OFF"]


def read_text(path):
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def read_json(path):
    """Read a JSON file. Returns {} if it is missing or broken."""
    try:
        data = json.loads(read_text(path))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def as_dict(value):
    return value if isinstance(value, dict) else {}


def clean(text):
    """Remove control characters, so a file can't mess with your terminal."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(text)).strip()


def tokens(text):
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def arrived(path):
    """The date a file appeared here. A plugin update can reset this date.

    The "modified" date can't be trusted, because it is often copied from the
    original. So use the created date or, on Linux, the last change of any kind.
    """
    try:
        info = os.stat(path)
        when = getattr(info, "st_birthtime", info.st_ctime)
        if os.environ.get("ODD_ONES_PRETEND_DATES"):
            when = info.st_mtime  # only for tests.py and practice.py
        return date.fromtimestamp(when).isoformat()
    except OSError:
        return None


def is_new(item):
    limit = (date.today() - timedelta(days=NEW_DAYS)).isoformat()
    return bool(item["arrived"]) and item["arrived"] >= limit


def can_judge(since):
    """Is the chat history long enough to call something unused?"""
    return bool(since) and since < (date.today() - timedelta(days=NEW_DAYS)).isoformat()


def folder_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def unquote(value):
    """Undo YAML quoting: "say \\"hi\\"" means say "hi"."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r'\\(["\\/])', r"\1", value[1:-1])
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return re.split(r"\s#", value)[0].strip()  # drop a comment


def frontmatter(text):
    """Read the simple 'key: value' block at the top of a SKILL.md file."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    found, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"([A-Za-z_-]+):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            # ">-" and "|" mean "the text starts on the next line"
            found[key] = [] if re.fullmatch(r"[>|][+-]?", value) else [value]
            if value.startswith("["):
                found[key] = []  # a list, not text
        elif key and line.strip():
            found[key].append(line.strip())
    return {k: unquote(" ".join(v)) for k, v in found.items()}


def body_of(text):
    """The part after the header, which is what Claude reads on use."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for number, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return "\n".join(lines[number + 1:]).strip()
    return text.strip()


def describe(info, text):
    """The description Claude shows in its list. Checked against Claude 2.1.354."""
    description = info.get("description", "")
    if not description:
        # Claude falls back to the first line of the text
        first = next((l.strip() for l in body_of(text).splitlines() if l.strip()), "Skill")
        first = re.sub(r"^#+\s+", "", first)
        description = first if len(first) <= 100 else first[:97] + "..."
    if info.get("when_to_use"):
        description += " - " + info["when_to_use"]
    if len(description) > MAX_DESCRIPTION:
        description = description[:MAX_DESCRIPTION - 1] + "\u2026"
    return description


def make_item(kind, name, source, file, size, enabled=True):
    text = read_text(file)
    info = frontmatter(text)
    # Claude always sees the name and description. It opens the rest on use.
    description = describe(info, text)
    listing = "- %s: %s" % (name, description)
    if kind == "agent":
        listing += " (Tools: %s)" % (info.get("tools") or "*")
    hidden = info.get("disable-model-invocation", "").lower() == "true"
    return {
        "kind": kind,
        "name": clean(name),
        "source": clean(source),
        "description": clean(description),
        "enabled": enabled,
        "always_tokens": tokens(listing) if enabled and not hidden else 0,
        "when_used_tokens": tokens(body_of(text)),
        "size_bytes": size,
        "arrived": arrived(file),
        "path": str(file),
    }


def custom_paths(base, value):
    """A plugin can list its own folders or files in plugin.json."""
    values = value if isinstance(value, list) else [value]
    return [base / v for v in values if isinstance(v, str)]


def scan_folder(base, source, prefix="", enabled=True, manifest=None):
    """Find skills, commands and agents in one folder, named as Claude names them."""
    manifest = manifest or {}
    items, seen = [], set()

    def add(kind, name, file, size):
        real = (kind, os.path.realpath(file))
        if real not in seen:
            seen.add(real)
            items.append(make_item(kind, prefix + name, source, file, size, enabled))

    def add_skill(file, is_root):
        # Usually the folder name counts. A skill at the top of a plugin has no
        # folder of its own, so its written name counts instead.
        name = file.parent.name
        if is_root:
            name = frontmatter(read_text(file)).get("name") or prefix.rstrip(":") or name
        add("skill", name, file, folder_size(file.parent))

    # Extra skill folders are added to the normal one
    for folder in [base / "skills"] + custom_paths(base, manifest.get("skills")):
        for file in sorted(folder.glob("*/SKILL.md")):
            add_skill(file, False)
        if folder != base / "skills" and (folder / "SKILL.md").is_file():
            add_skill(folder / "SKILL.md", folder.resolve() == base.resolve())
    if prefix and (base / "SKILL.md").is_file():
        add_skill(base / "SKILL.md", True)

    # Extra command and agent folders replace the normal one
    for kind in ("command", "agent"):
        for folder in custom_paths(base, manifest.get(kind + "s")) or [base / (kind + "s")]:
            single = folder.is_file()
            for file in [folder] if single else sorted(folder.glob("**/*.md")):
                if not file.is_file():
                    continue
                parts = [] if single else list(file.relative_to(folder).parts[:-1])
                name = file.stem
                if kind == "agent":
                    # Agents go by the name written inside the file
                    name = frontmatter(read_text(file)).get("name")
                    if not name:
                        continue  # Claude doesn't load these
                    parts = parts if prefix else []
                add(kind, ":".join(parts + [name]), file, file.stat().st_size)
    return items


def server_items(config, source, path, enabled=True):
    """List MCP servers by name only. Their settings can contain passwords."""
    # A plugin's .mcp.json may leave out the outer "mcpServers" key.
    servers = as_dict(config.get("mcpServers", config if path.name == ".mcp.json" else {}))
    return [{
        "kind": "mcp server", "name": clean(name), "source": clean(source),
        "description": "", "enabled": enabled,
        "always_tokens": None,  # can't be known without starting the server
        "when_used_tokens": None, "size_bytes": None, "path": str(path),
        # Hand-edited config files say nothing about when a server was added
        "arrived": arrived(path) if source.startswith("plugin: ") else None,
    } for name in sorted(servers)]


def scan_plugin(base, name, enabled=True, label=None):
    label = label or "plugin: " + name
    file = base / ".claude-plugin/plugin.json"
    manifest = read_json(file)
    items = scan_folder(base, label, name + ":", enabled, manifest)
    items += server_items(read_json(base / ".mcp.json"), label, base / ".mcp.json", enabled)
    servers = manifest.get("mcpServers")
    if isinstance(servers, dict):
        items += server_items(manifest, label, file, enabled)
    for extra in custom_paths(base, servers):
        if extra.name != ".mcp.json":
            items += server_items(read_json(extra), label, extra, enabled)
    for item in items:
        item["plugin"] = name
    return items


def scan_own_plugins():
    """A folder in ~/.claude/skills can be a whole plugin of its own."""
    items = []
    for file in sorted((CLAUDE / "skills").glob("*/.claude-plugin/plugin.json")):
        folder = file.parent.parent
        name = str(read_json(file).get("name") or folder.name)
        for item in scan_plugin(folder, name, label="you added"):
            if item["path"] != str(folder / "SKILL.md"):  # already listed as a skill
                item["folder"] = str(folder)  # its parts can only be removed together
                items.append(item)
    return items


def live_folder(full_name, marketplaces):
    """Plugins added from a folder on this computer are read from that folder,
    not from the installed copy. Returns that folder, or None."""
    name, _, market = full_name.rpartition("@")
    source = as_dict(as_dict(marketplaces.get(market)).get("source"))
    if source.get("source") != "directory" or not isinstance(source.get("path"), str):
        return None
    root = Path(source["path"])
    plugins = read_json(root / ".claude-plugin/marketplace.json").get("plugins")
    for plugin in plugins if isinstance(plugins, list) else []:
        if as_dict(plugin).get("name") == name and isinstance(plugin.get("source"), str):
            folder = root / plugin["source"]
            return folder if folder.is_dir() else None
    return None


def desktop_plugins(account):
    """Folders for plugins added through the desktop app, for one account."""
    user = str(account.get("accountUuid") or "")
    org = str(account.get("organizationUuid") or "")
    if not user or not org:
        return []
    folders = [DESKTOP / "skills-plugin" / org / user]
    folders += sorted((DESKTOP / user / org / "rpm").glob("plugin_*"))
    return [f for f in folders if f.is_dir()]


def scan(project=None):
    settings = read_json(CLAUDE / "settings.json")
    main_config = read_json(MAIN_CONFIG)
    items = scan_folder(CLAUDE, "you added") + scan_own_plugins()

    # Plugins installed from the command line
    switched_on = as_dict(settings.get("enabledPlugins"))
    installed = as_dict(read_json(CLAUDE / "plugins/installed_plugins.json").get("plugins"))
    marketplaces = read_json(CLAUDE / "plugins/known_marketplaces.json")
    for full_name, installs in sorted(installed.items()):
        live = live_folder(full_name, marketplaces)
        seen = set()
        for install in installs if isinstance(installs, list) else []:
            install = as_dict(install)
            path, enabled = install.get("installPath"), switched_on.get(full_name) is True
            if install.get("scope") in ("project", "local"):
                # Installed for one project, so it only loads in that project
                home = install.get("projectPath")
                if not project or not isinstance(home, str) or Path(home).resolve() != project:
                    continue
                enabled = any(as_dict(read_json(project / ".claude" / f).get("enabledPlugins"))
                              .get(full_name) is True for f in ("settings.json", "settings.local.json"))
            if live:
                path = str(live)
            if isinstance(path, str) and path not in seen:
                seen.add(path)
                parts = scan_plugin(Path(path), full_name.split("@")[0], enabled)
                for part in parts:
                    part["plugin_id"] = full_name  # cleanup.py needs this
                items += parts

    # Plugins added through the desktop app
    for folder in desktop_plugins(as_dict(main_config.get("oauthAccount"))):
        name = read_json(folder / ".claude-plugin/plugin.json").get("name") or folder.name
        items += scan_plugin(folder, str(name))

    # MCP servers set up by hand
    items += server_items(main_config, "you added", MAIN_CONFIG)
    desktop_config = DESKTOP.parent / "claude_desktop_config.json"
    items += server_items(read_json(desktop_config), "desktop app", desktop_config)

    if project:
        items += scan_folder(project / ".claude", "project: " + project.name)
        items += server_items(read_json(project / ".mcp.json"),
                              "project: " + project.name, project / ".mcp.json")
    return items


def disk_total(items):
    """Add up sizes, but count a folder inside another counted folder once."""
    total, last = 0, None
    folders = {}
    for item in items:
        if item["size_bytes"] is not None:
            path = Path(item["path"])
            folders[path.parent if item["kind"] == "skill" else path] = item["size_bytes"]
    for path in sorted(folders):
        if last is None or last not in path.parents:
            total, last = total + folders[path], path
    return total


def show_size(size):
    if size is None:
        return "-"
    if size >= 1_000_000:
        return "%.1f MB" % (size / 1_000_000)
    return "%.0f KB" % max(1, size / 1000)


def show_number(value):
    return "unknown" if value is None else format(value, ",")


def short_path(path):
    return clean(path.replace(str(HOME), "~", 1))


def make_units(items):
    """Group items into things you can switch off: [(name, items), ...].

    A plugin is one unit. Things you added yourself can go one by one.
    """
    units = {}
    for item in items:
        plugin = item["source"].startswith("plugin: ")
        name = item["source"] if plugin else item["name"]
        if item.get("folder"):
            name = Path(item["folder"]).name
        units.setdefault((name, item["source"]), []).append(item)
    return [(name, group) for (name, _), group in units.items()]


def print_flags(items, pairs, since):
    print("ODD ONES OUT\n")

    risks = [(i, f) for i in items for f in i["flags"] if f["type"] == "risk"]
    serious = [r for r in risks if r[1]["level"] == "serious"]
    minor = [r for r in risks if r[1]["level"] == "minor"]
    print("Risky: %d serious" % len(serious))
    for item, flag in serious:
        more = " (and %d more places)" % flag["more"] if flag["more"] else ""
        print("  ! %s %s%s" % (item["name"], flag["reason"], more))
        print("      %s, line %d" % (short_path(flag["file"]), flag["line"]))
    if minor:
        print("  Minor, and often harmless:")
        for item, flag in minor:
            print("  - %s %s" % (item["name"], flag["reason"]))

    print("\nDuplicates: %d found" % len(pairs))
    for one, two, reason in pairs:
        print("  - %s and %s (%s)" % (one["name"], two["name"], reason))

    unused = [i for i in items if any(f["type"] == "unused" for f in i["flags"])]
    if not can_judge(since):
        print("\nUnused: I can't tell yet. I need more than %d days of chat history." % NEW_DAYS)
    else:
        print("\nUnused for more than a week: %d items, descriptions about %s tokens" % (
        len(unused), format(sum(i["always_tokens"] or 0 for i in unused), ",")))
    for item in sorted(unused, key=lambda i: -(i["always_tokens"] or 0))[:5]:
        print("  - %s (%s tokens)" % (item["name"], show_number(item["always_tokens"])))
    if len(unused) > 5:
        print("  - and %d more, marked with a 0 and no (new) above" % (len(unused) - 5))

    advice = {}
    for name, group in make_units(items):
        advice.setdefault(suggest(group, is_new, can_judge(since)), []).append(name)
    print("\nSUGGESTIONS")
    for (action, reason), names in sorted(
            advice.items(), key=lambda a: (ORDER.index(a[0][0]), a[0][1])):
        print("  %s: %s" % (action, reason))
        for name in names:
            print("    - %s" % name)
    print()


def print_cost(items, listing):
    """Say what the skill list really costs, measured from Claude's own logs."""
    print("WHAT IT COSTS\n")
    if not listing:
        print("  I couldn't find Claude's own skill list in your chat logs, so I can't measure\n"
              "  the real cost. Claude limits that list, so it may be less than the total below.\n")
        return
    print("  In your chat on %s, Claude loaded a list of %d skills and commands.\n"
          "  It was %s characters long, which is roughly %s tokens." % (
              listing["date"], listing["count"], format(listing["chars"], ","),
              format(round(listing["chars"] / CHARS_PER_TOKEN, -2), ",.0f")))
    if listing["shortened"]:
        print("  The list was full, so Claude cut %d descriptions short to make them fit.\n"
              "  Removing things you don't use gives the rest more room, which helps Claude\n"
              "  pick the right one. It may not make the list itself smaller." % listing["shortened"])
    known = {i["name"] for i in items}
    other = sorted(clean(n) for n in listing["names"] if n not in known)
    if other:
        print("  %d of them aren't in this report. Most are built into Claude:\n    %s" % (
            len(other), "\n    ".join(textwrap.wrap(", ".join(other), 76))))
    print()


def print_summary(items, since, pairs):
    """The short version, before the full tables."""
    flags = [f for i in items for f in i["flags"]]
    serious = sum(f["type"] == "risk" and f["level"] == "serious" for f in flags)
    unused = [i for i in items if any(f["type"] == "unused" for f in i["flags"])]
    remove = [name for name, group in make_units(items)
              if suggest(group, is_new, can_judge(since))[0] == "CONSIDER REMOVING"]
    print("AT A GLANCE")
    print("  Installed:             %d" % len(items))
    if can_judge(since):
        print("  Not used:              %d (about %s tokens of descriptions)" % (
            len(unused), format(sum(i["always_tokens"] or 0 for i in unused), ",")))
    else:
        print("  Not used:              can't tell yet, not enough chat history")
    print("  Look-alikes:           %d" % len(pairs))
    print("  Serious warning signs: %d" % serious)
    if remove:
        more = " and %d more" % (len(remove) - 3) if len(remove) > 3 else ""
        print("  Consider removing:     %s%s" % (", ".join(remove[:3]), more))
    print("  Not used leaves out anything that arrived in the last %d days.\n"
          "  The details are below.\n" % NEW_DAYS)


def print_report(items, since, pairs, listing):
    print("\nCATCH ODD ONES OUT - what's installed in your Claude\n")
    if not items:
        print("Nothing found.")
        return
    print_summary(items, since, pairs)
    groups = {}
    for item in items:
        groups.setdefault(item["source"], []).append(item)

    def cost(group):
        return sum(i["always_tokens"] or 0 for i in group)

    for source, group in sorted(groups.items(), key=lambda g: -cost(g[1])):
        print("%s  (%d items, descriptions: about %s tokens)"
              % (source.upper(), len(group), format(cost(group), ",")))
        print("  %-44s %-11s %8s %10s %9s %6s  %s" % (
            "name", "type", "listed", "when used", "disk", "uses", "last used"))
        for i in sorted(group, key=lambda i: -(i["always_tokens"] or 0)):
            name = i["name"] + ("" if i["enabled"] else " (off)")
            print("  %-44s %-11s %8s %10s %9s %6s  %s" % (
                name[:44], i["kind"], show_number(i["always_tokens"]),
                show_number(i["when_used_tokens"]), show_size(i["size_bytes"]),
                show_number(i["uses"]), i["last_used"] or ("- (new)" if is_new(i) else "-")))
        print()

    if since:
        print("NOT USED since your history starts (%s)" % since)
        rows = sorted(groups.items(), key=lambda g: -cost(g[1]))
        for source, group in rows + [("all together", items)]:
            unused = [i for i in group if not i["uses"]]
            new = [i for i in unused if is_new(i)]
            print("  %-26s %3d of %-3d (%d of them new)  descriptions about %s tokens" % (
                source[:26], len(unused), len(group), len(new), format(cost(unused), ",")))
        print()
    else:
        print("I found no chat history, so I can't tell what you use.\n")

    print_cost(items, listing)
    print_flags(items, pairs, since)
    print("TOTAL: %d items, descriptions about %s tokens, %s on disk" % (
        len(items), format(cost(items), ","),
        show_size(disk_total(items))))
    print("""
listed    = estimated tokens for the full name and description. Claude keeps a list
            of these in every chat, and may cut some short to fit
when used = estimated tokens added when Claude opens that item. It can be much more
            if the skill then opens other files
uses      = times used, from Claude's chat logs and skill counter on this computer.
            Use in Cowork, on claude.ai or on other devices is not counted
(new)     = arrived or was updated in the last %d days, so it's too early to judge
A warning sign means "worth a look", not "this is malware". No warning sign is
not a promise that something is safe.
Not used doesn't mean useless: it may be something you rarely need.
A skill and a command with the same name share one count.
Token numbers are estimates, and depend on which Claude model you use.
Not included: plugins installed for one project (add --project), connectors from
your claude.ai account (like Gmail), and skills built into Claude itself. MCP server costs show as "unknown".
Nothing was changed.""" % NEW_DAYS)


def full_scan(project=None):
    """Inventory, usage and flags together."""
    items = scan(project)
    found, since, listing = read_usage(CLAUDE, read_json(MAIN_CONFIG))
    add_usage(items, found)
    pairs = add_flags(items, is_new, can_judge(since))
    return items, since, pairs, listing


def safe_output():
    """Windows can't print every character. Show "?" instead of crashing."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def main():
    safe_output()
    parser = argparse.ArgumentParser(description="List what is installed in your Claude.")
    parser.add_argument("--json", action="store_true", help="print the data as JSON")
    parser.add_argument("--project", type=Path, help="also scan this project folder")
    args = parser.parse_args()
    project = args.project.expanduser().resolve() if args.project else None
    if project and not project.is_dir():
        parser.error("I can't find that project folder: %s" % project)
    items, since, pairs, listing = full_scan(project)
    if args.json:
        print(json.dumps(items, indent=2))
    else:
        print_report(items, since, pairs, listing)


if __name__ == "__main__":
    main()
