#!/usr/bin/env python3
"""The monthly release's dates, draft notes and files. .github/workflows/release.yml runs it; nothing else does.

    python3 .github/release.py version             print the version to cut today, or nothing
    python3 .github/release.py notes OLD NEW       draft the notes: NEW's changelog entries that OLD lacks
    python3 .github/release.py files COMMIT FOLDER write <name>.json into FOLDER for each extension, at COMMIT
"""
import datetime
import json
import re
import sys
from pathlib import Path

REPO = "https://github.com/SanvioLabs/sanvio-factory-extensions"
EXTENSIONS = Path(__file__).resolve().parent.parent / "extensions"
LIMIT = 60000  # GitHub refuses a pull request body over 65,536 characters
HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})(?::| ·) *(.+)$")
INTRO = ("<!-- A draft. Write two or three sentences here on what this release means for someone who uses it, and "
         "correct anything below. When this merges, this text becomes the release page. -->\n")


def version(today):
    """'2027.01' on the Tuesday a week before the month's last Tuesday, the day a release is cut; '' on any other."""
    week = datetime.timedelta(days=7)
    cut = today.weekday() == 1 and (today + week).month == today.month and (today + 2 * week).month != today.month
    return today.strftime("%Y.%m") if cut else ""


def entries(text):
    """[(heading, name, body)] of a changelog, in its order."""
    found = []
    for line in text.splitlines():
        match = HEADING.match(line)
        if match:
            found.append((line, match.group(2).strip(), []))
        elif found:
            found[-1][2].append(line)
    return [(heading, name, "\n".join(body).strip()) for heading, name, body in found]


def paragraph(body):
    """The entry's first paragraph on one line, without links: they're relative to the changelog, not the page."""
    first = " ".join(body.split("\n\n")[0].split())
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", first)


def to_do(body):
    """What the entry's **Do:** line asks, or '' when it asks nothing."""
    match = re.search(r"^\*\*Do:\*\* *(.+?)(?:\n\n|\Z)", body, re.S | re.M)
    if not match:
        return ""
    asked = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", " ".join(match.group(1).split()))
    return "" if re.match(r"nothing\b", asked, re.I) else asked


def notes(old, new):
    have = {heading for heading, _, _ in entries(old)}
    fresh = [entry for entry in entries(new) if entry[0] not in have]
    actions = ["- **{}:** {}".format(name, to_do(body)) for _, name, body in fresh if to_do(body)]
    full = ["- **{}.** {}".format(name.rstrip("."), paragraph(body)) for _, name, body in fresh]
    short = ["- " + name for _, name, _ in fresh]

    def page(changes, asks):
        parts = [INTRO]
        if asks:
            parts.append("## What you need to do\n\n" + "\n".join(asks) + "\n")
        parts.append("## What's new\n\n" + ("\n".join(changes) or "No changelog entries.") + "\n")
        return "\n".join(parts)

    for draft in (page(full, actions), page(short, actions), page(short, [])):
        if len(draft) <= LIMIT:
            return draft
    return draft[:LIMIT].rsplit("\n", 1)[0] + "\n"


def files(commit, folder, extensions=EXTENSIONS):
    """Write one <name>.json per extension into folder: its name, repo, path and commit. Stops, writing nothing, on a
    commit that isn't 40 hex characters or on an extension.json whose name isn't its folder's."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        sys.exit("files: the commit must be 40 hex characters, not {!r}".format(commit))
    found = {}
    for path in sorted(Path(extensions).iterdir()):
        if not path.is_dir():
            continue
        name = json.loads((path / "extension.json").read_text(encoding="utf-8")).get("name")
        if name != path.name:
            sys.exit("files: extensions/{}/extension.json names {!r}, not {!r}".format(path.name, name, path.name))
        found[name] = {"name": name, "repo": REPO, "path": "extensions/" + name, "commit": commit}
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, record in found.items():
        (folder / (name + ".json")).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def main(argv):
    if argv == ["version"]:
        print(version(datetime.datetime.now(datetime.timezone.utc).date()))
    elif len(argv) == 3 and argv[0] == "notes":
        print(notes(*(Path(path).read_text(encoding="utf-8") for path in argv[1:])), end="")
    elif len(argv) == 3 and argv[0] == "files":
        files(argv[1], argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
