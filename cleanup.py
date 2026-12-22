#!/usr/bin/env python3
"""Catch Odd Ones Out - step 4: clean up, with your OK and an undo.

    python3 cleanup.py                 go through what the report suggests
    python3 cleanup.py seed-deck       pick something yourself
    python3 cleanup.py --undo          put the last cleanup back

Nothing is ever deleted. Skills, commands and agents you added are MOVED to a
backup folder. Plugins from the command line are switched off in Claude's
settings. Every change needs you to type "y" first.
"""
import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from checks import suggest
from scan import CLAUDE, HOME, can_judge, clean, full_scan, is_new, make_units, safe_output, short_path

BACKUPS = HOME / ".catch-odd-ones-out" / "backups"
SETTINGS = CLAUDE / "settings.json"


def ask(question):
    """Only a clear yes counts. Pressing Enter means no."""
    try:
        return input(question + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


def write_json(path, data):
    """Write to a temporary file first, so a crash can't leave half a file."""
    path = Path(os.path.realpath(path))
    temporary = path.with_name(path.name + ".odd-ones-tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if path.exists():
        shutil.copymode(path, temporary)
    os.replace(temporary, path)


def read_settings():
    """Unlike the report, this stops on a broken file instead of guessing."""
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("enabledPlugins", {}), dict):
        raise ValueError("settings.json doesn't look the way I expected")
    return data


def plan_for(group):
    """Work out how to switch something off. Returns (changes, explanation)."""
    first = group[0]
    if first.get("plugin_id"):
        plugin = first["plugin_id"]
        if not first["enabled"]:
            return [], "It is already switched off."
        try:
            known = read_settings().get("enabledPlugins", {})
        except (OSError, ValueError):
            return [], "I can't read Claude's settings.json, so I won't touch it."
        if known.get(plugin) is not True:
            return [], "It is switched on somewhere else, such as inside a project."
        return ([{"type": "plugin", "plugin": plugin}],
                "Switch off the whole plugin (%d parts) in Claude's settings." % len(group))
    if first["source"].startswith("plugin: "):
        return [], "The Claude desktop app manages this plugin. Remove it in the app instead."
    if first["source"] != "you added":
        return [], "I only clean up things you added yourself."
    files = [i for i in group if i["kind"] != "mcp server" or i.get("folder")]
    if not files:
        return [], "To remove this MCP server, run: claude mcp remove %s" % first["name"]
    changes = []
    for item in files:
        path = Path(item["path"])
        # A skill is a whole folder. Commands and agents are single files.
        path = path.parent if item["kind"] == "skill" else path
        change = {"type": "move", "from": item.get("folder") or str(path)}
        if change not in changes:
            changes.append(change)
    return changes, "Move to the backup folder: %s" % ", ".join(
        short_path(c["from"]) for c in changes)


def new_batch():
    """Make a fresh backup folder, named after the current time."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    for number in range(1, 1000):
        folder = BACKUPS / (stamp if number == 1 else "%s_%03d" % (stamp, number))
        try:
            folder.mkdir(parents=True, mode=0o700)
            return folder
        except FileExistsError:
            continue
    raise OSError("I couldn't make a backup folder")


def apply_change(change, batch, record):
    """Write down what we're about to do, then do it. That order keeps undo safe."""
    if change["type"] == "move":
        place = batch / str(len(record))
        place.mkdir()
        change["backup"] = str(place / Path(change["from"]).name)
    record.append(change)
    write_json(batch / "record.json", record)
    if change["type"] == "move":
        shutil.move(change["from"], change["backup"])
    else:
        settings = read_settings()
        settings["enabledPlugins"][change["plugin"]] = False
        write_json(SETTINGS, settings)


def clean_up(wanted):
    items, since, _, _ = full_scan()
    units = make_units(items)
    if wanted:
        chosen = []
        for name in wanted:
            matches = [u for u in units if name in (u[0], u[0].replace("plugin: ", "", 1))]
            if not matches:
                inside = [i for i in items if i["name"] == name]
                print("I can't find \"%s\".%s" % (clean(name), (
                    " It is part of a plugin, and a plugin can only be switched off"
                    " as a whole." if inside else " Check the name in the report.")))
            chosen += [m for m in matches if m not in chosen]
    else:
        chosen = [u for u in units
                  if suggest(u[1], is_new, can_judge(since))[0] in ("REVIEW", "CONSIDER REMOVING")]
        if not chosen:
            print("Nothing to clean up: the report doesn't suggest removing anything.\n"
                  "To pick something yourself, run: python3 cleanup.py NAME")
            return

    batch, record = None, []
    for name, group in chosen:
        action, reason = suggest(group, is_new, can_judge(since))
        changes, explanation = plan_for(group)
        print("\n%s" % name)
        print("  Suggestion:  %s (%s)" % (action.lower(), reason))
        for item in group:
            for flag in item["flags"]:
                if flag.get("level") == "serious":
                    print("  Warning:     %s\n               %s, line %d" % (
                        flag["reason"], short_path(flag["file"]), flag["line"]))
        print("  %s %s" % ("What I'd do:" if changes else "Can't do it: ", explanation))
        if not changes:
            continue
        if not ask("  Do this?"):
            print("  Left alone.")
            continue
        try:
            batch = batch or new_batch()
            for change in changes:
                apply_change(change, batch, record)
            print("  Done.")
        except (OSError, ValueError) as problem:
            print("  That didn't work: %s" % problem)
            print("  I stopped here. Use --undo to put back anything already changed.")
            break

    if record:
        print("\nBackup: %s" % short_path(str(batch)))
        print("Start a new Claude chat to see the change.")
        print("Changed your mind? Run: python3 cleanup.py --undo")
    else:
        print("\nNothing was changed.")


def undo_change(change):
    """Returns (is it finished, message)."""
    if change["type"] == "plugin":
        settings = read_settings()
        plugins = settings.get("enabledPlugins", {})
        if plugins.get(change["plugin"]) is False:
            plugins[change["plugin"]] = True
            write_json(SETTINGS, settings)
        return True, "Switched on: %s" % change["plugin"]
    original, backup = Path(change["from"]), Path(change["backup"])
    if not os.path.lexists(backup):
        if os.path.lexists(original):
            return True, "Already in place: %s" % short_path(str(original))
        return False, "Missing from the backup: %s" % short_path(str(backup))
    if os.path.lexists(original):
        return False, "Skipped, something with that name is there now: %s\n    Your backup is safe: %s" % (
            short_path(str(original)), short_path(str(backup)))
    original.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(backup), str(original))
    return True, "Put back: %s" % short_path(str(original))


def undo():
    batches = sorted(BACKUPS.glob("*/record.json"))
    if not batches:
        print("There is nothing to undo.")
        return
    record_file = batches[-1]
    record = json.loads(record_file.read_text(encoding="utf-8"))
    print("The last cleanup (%s) changed:" % record_file.parent.name)
    for change in record:
        print("  - %s" % (change.get("plugin") or short_path(change["from"])))
    if not ask("Put it all back?"):
        print("Nothing was changed.")
        return
    left = []
    for change in reversed(record):
        try:
            finished, message = undo_change(change)
        except (OSError, ValueError) as problem:
            finished, message = False, "That didn't work: %s" % problem
        print("  %s" % message)
        if not finished:
            left.insert(0, change)
    if left:
        write_json(record_file, left)
        print("Some things were not put back. Fix the problem above, then run --undo again.")
        return
    # Everything is back. Tidy up: rmdir only ever removes EMPTY folders.
    record_file.unlink()
    for folder in list(record_file.parent.iterdir()) + [record_file.parent]:
        try:
            folder.rmdir()
        except OSError:
            pass
    print("All done. Start a new Claude chat to see the change.")


def main():
    safe_output()
    parser = argparse.ArgumentParser(description="Clean up your Claude, one yes at a time.")
    parser.add_argument("names", nargs="*", metavar="NAME", help="what to clean up")
    parser.add_argument("--undo", action="store_true", help="put the last cleanup back")
    args = parser.parse_args()
    if args.undo and args.names:
        parser.error("--undo works on the whole last cleanup, so don't add a name")
    try:
        undo() if args.undo else clean_up(args.names)
    except KeyboardInterrupt:
        print("\nStopped. Run --undo if you want to put anything back.")
        sys.exit(1)


if __name__ == "__main__":
    main()
