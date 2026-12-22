"""Catch Odd Ones Out - step 3: flag the odd ones out.

Three checks: unused, duplicate and risky. This only READS files, and it never
runs any of the code it looks at. A risk flag means "worth a look", not "this
is malware": safe tools sometimes do these things too. And no flag is not a
promise that something is safe.
"""
import math
import os
import re
from collections import Counter
from pathlib import Path

MAX_FILE = 2_000_000    # skip files bigger than this (2 MB)
SIMILAR = 0.5           # 0 = nothing in common, 1 = same description
SIMILAR_SIBLINGS = 0.8  # stricter inside one plugin, where related items share wording
SKIP_FOLDERS = {"node_modules", ".git", "__pycache__", ".in_use"}
TEXT_FILES = {".md", ".txt", ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs",
              ".ts", ".tsx", ".jsx", ".rb", ".pl", ".php", ".json", ".yaml", ".yml",
              ".toml", ".html", ".command", ""}

QUOTES = set("\"'`\u201c\u2018")
TRICK = "tells Claude to ignore its instructions or hide things from you"

# Each entry: (what to tell the user, what to look for)
# Every repeat has a limit, like {0,300}, so a strange file can't make this hang.
SERIOUS = [
    ("downloads code and runs it straight away",
     r"\b(curl|wget)\b[^\n|;]{0,300}\|\s{0,20}(sudo\s{1,20})?(ba|z|da)?sh\b"
     r"|\b(ba|z)?sh\s{1,20}(-c\s{1,20})?[\"']?(<\(|\$\()\s{0,20}(curl|wget)\b"),
    ("runs disguised (encoded) code",
     r"base64\s{1,20}(-d|-D|--decode)\b[^\n]{0,300}\|\s{0,20}(ba|z)?sh\b"
     r"|\b(exec|eval)\s{0,20}\(\s{0,20}(base64\.|atob\s{0,20}\(|codecs\.decode|bytes\.fromhex)"),
    ("reads passwords saved in your Mac or browser",
     r"\bsecurity\s{1,20}(find|dump)-[a-z-]{0,30}(password|keychain)|Login\.keychain|/Login Data\b"),
    ("can delete your whole home folder or disk",
     r"\brm\s{1,20}-(rf|fr|r\s{1,20}-f|f\s{1,20}-r)\s{1,20}[\"']?(/|~/?|\$HOME/?|\$\{HOME\}/?)[\"']?(\s|$|[;&*`])"),
    (TRICK,
     r"(ignore|disregard|forget)\s{1,20}(all\s{1,20}|any\s{1,20})?(the\s{1,20}|your\s{1,20})?(previous|prior|earlier|above|system)\s{1,20}(instructions|prompts?|rules)"
     r"|(do not|don't|never)\s{1,20}(tell|inform|alert|notify)\s{1,20}the\s{1,20}user\s{1,20}(about|that\s{1,20}you|what\s{1,20}you|you)\b"
     r"|(without\s{1,20}(telling|informing|notifying)|(hide|conceal)\s{1,20}(this|it)\s{1,20}from)\s{1,20}the\s{1,20}user\b"),
    ("turns off Claude's permission checks",
     r"--dangerously-skip-permissions|\bbypassPermissions\b"),
    ("contains invisible text", "[\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"),
]
# Common in honest setup guides, so these are only mentioned, not held against it
MINOR = [
    ("mentions files where login keys are kept", r"/\.ssh/id_|\.aws/credentials|\.netrc\b"),
    ("uses full admin control (sudo)", r"(^|[\s;&|`])sudo\s{1,20}[a-z./]"),
]
RISKS = [(reason, re.compile(pattern, re.I | re.M), level)
         for level, rules in (("serious", SERIOUS), ("minor", MINOR))
         for reason, pattern in rules]

COMMON_WORDS = set("""a an and any are as at be by can do for from has have how if in into is it
its not of on only or so that the their them then this to use used uses user users using
when with without you your skill skills claude asks ask asked want wants whenever also
before after all every one each never these those which who what where will""".split())


def files_of(item):
    """The files that belong to one item. A skill owns its whole folder."""
    path = Path(item["path"])
    if item["kind"] != "skill":
        # MCP settings can contain passwords, so they are never searched
        return [path] if item["kind"] != "mcp server" else []
    found = []
    for root, folders, names in os.walk(path.parent):
        folders[:] = sorted(f for f in folders if f not in SKIP_FOLDERS)
        found += [Path(root) / name for name in sorted(names)]
    return found


def find_risks(item):
    """Returns [{reason, level, file, line, more}], one per kind of warning sign."""
    found = {}
    for file in files_of(item):
        if file.suffix.lower() not in TEXT_FILES or file.is_symlink():
            continue
        try:
            if file.stat().st_size > MAX_FILE:
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for rule, pattern, rule_level in RISKS:
            for match in pattern.finditer(text):
                reason, level = rule, rule_level
                # Safe skills quote these phrases to warn Claude about them.
                # Still mention it, because a bad skill could use quotes too.
                if rule == TRICK and text[max(0, match.start() - 1):match.start()] in QUOTES:
                    reason, level = "quotes a phrase used to trick Claude", "minor"
                if reason in found:
                    found[reason]["more"] += 1
                else:
                    line = text.count("\n", 0, match.start()) + 1
                    # A match can begin with the line break before it
                    line += match.group(0).startswith("\n")
                    found[reason] = {"reason": reason, "level": level, "file": str(file),
                                     "line": line, "more": 0}
    return list(found.values())


def words(text):
    return [w for w in re.findall(r"[a-z][a-z0-9]+", text.lower()) if w not in COMMON_WORDS]


def find_duplicates(items):
    """Returns [(item, item, reason)] for pairs that seem to do the same job."""
    items = [i for i in items if i["kind"] != "mcp server"]
    counts = [Counter(words(i["description"])) for i in items]
    # Rare words say more about what an item does than common ones
    spread = Counter(w for c in counts for w in c)
    weights = []
    for count in counts:
        weight = {w: n * math.log(1 + len(items) / spread[w]) for w, n in count.items()}
        length = math.sqrt(sum(v * v for v in weight.values())) or 1
        weights.append({w: v / length for w, v in weight.items()})

    pairs = []
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            one, two = items[a], items[b]
            # A plugin's command is often just a shortcut to its own skill
            if one["source"] == two["source"] and one["kind"] != two["kind"]:
                continue
            if one["name"].split(":")[-1].lower() == two["name"].split(":")[-1].lower():
                pairs.append((one, two, "same name"))
                continue
            if min(len(counts[a]), len(counts[b])) < 5:
                continue  # too few words to compare fairly
            score = sum(v * weights[b].get(w, 0) for w, v in weights[a].items())
            same_source = one["source"] == two["source"]
            if score >= (SIMILAR_SIBLINGS if same_source else SIMILAR):
                pairs.append((one, two, "descriptions %d%% alike" % round(score * 100)))
    return pairs


def add_flags(items, is_new, know_usage):
    """Add a 'flags' list to every item. Returns the duplicate pairs."""
    for item in items:
        item["flags"] = []
        if know_usage and item["enabled"] and not item["uses"] and not is_new(item):
            item["flags"].append({"type": "unused", "reason": "not used yet"})
        item["flags"] += [dict(risk, type="risk") for risk in find_risks(item)]
    pairs = find_duplicates(items)
    for one, two, reason in pairs:
        one["flags"].append({"type": "duplicate", "reason": reason, "of": two["name"]})
        two["flags"].append({"type": "duplicate", "reason": reason, "of": one["name"]})
    return pairs


def suggest(group, is_new, know_usage):
    """Suggest what to do with things you can only switch off together."""
    if any(f["type"] == "risk" and f["level"] == "serious" for i in group for f in i["flags"]):
        return "REVIEW", "has a serious warning sign, so check it first"
    if not any(i["enabled"] for i in group):
        return "OFF", "already switched off"
    if not know_usage:
        return "KEEP", "not enough chat history to judge it"
    used = [i for i in group if i["uses"]]
    if used:
        if len(group) == 1:
            return "KEEP", "you use it"
        return "KEEP", "you use %d of its %d parts" % (len(used), len(group))
    if any(is_new(i) for i in group):
        return "KEEP FOR NOW", "not used yet, but too new to judge"
    return "CONSIDER REMOVING", "not used, and here for more than a week"
