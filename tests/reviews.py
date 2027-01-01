"""Which extensions a person has reviewed, and at which commit (reviews.json).

    python3 tests/reviews.py record NAME --by GITHUB_LOGIN [--commit SHA]
    python3 tests/reviews.py list
    python3 tests/reviews.py check

record is for the person who did the review, never an agent. It writes this checkout's HEAD, their login and
today's date to that one entry, and refuses while that extension's folder has uncommitted changes. An entry from
another repo, such as workflows, takes its commit from --commit instead, since HEAD here says nothing about it.

list prints the reviewed entries as JSON. It leaves out any entry of this repo whose folder has changed since the
commit it was reviewed at, or whose commit isn't in this checkout to compare with. Another repo's entry is listed
with its commit and isn't compared.

check fails when a folder in extensions/ has no entry, an entry lacks a field, or an entry's category isn't one of
the file's categories. It names each review that's out of date, or can't be compared, without failing.

An entry's author and category, and the file's list of categories, are a person's to set. Until they are, each is
an empty value: check names what's waiting without failing, and record refuses that entry, so nothing is reviewed
with a gap in it. A field that's missing altogether, or any other field left empty, still fails.

A checkout with only the latest commit can't compare an older review, and says so. CI checks out every commit.

Standard library only, and Python 3.9.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path

THIS_REPO = "SanvioLabs/sanvio-factory-extensions"
FIELDS = ("name", "title", "summary", "author", "category", "repo", "folder")
# Set by a person, not from the repo: an empty value means not set yet.
A_PERSONS = ("author", "category")
REVIEW = ("commit", "reviewed_by", "reviewed_on")
# GitHub's rule: letters, digits and single hyphens between them, at most 39 characters.
LOGIN = re.compile(r"(?=[A-Za-z0-9-]{1,39}\Z)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
SHA = re.compile(r"[0-9a-f]{40}")


class Refused(Exception):
    pass


def git(root, *args):
    return subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True)


def load(root):
    path = root / "reviews.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused("there's no reviews.json at {}".format(root))
    except ValueError as e:
        raise Refused("reviews.json isn't JSON: {}".format(e))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise Refused('reviews.json needs an "entries" list')
    return data


def save(root, data):
    (root / "reviews.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def reviewed(entry):
    return bool(entry.get("commit"))


def local(entry):
    return entry.get("repo") == THIS_REPO


def changed(root, entry):
    """None when the folder is as it was at the review's commit, else why it doesn't count."""
    commit, folder = str(entry["commit"]), str(entry["folder"])
    if not SHA.fullmatch(commit):
        return "can't compare: commit isn't a full commit id"
    if git(root, "cat-file", "-e", commit + "^{commit}").returncode != 0:
        return "can't compare: commit {} isn't in this checkout".format(commit[:12])
    diff = git(root, "diff", "--quiet", commit, "HEAD", "--", folder)
    if diff.returncode == 1:
        return "out of date: {} has changed since {}".format(folder, commit[:12])
    if diff.returncode != 0:
        return "can't compare: {}".format(diff.stderr.strip() or "git diff failed")
    return None


def waiting(data):
    """What a person hasn't set yet. None of it fails check."""
    found = []
    if data.get("categories") == []:
        found.append("reviews.json lists no categories yet")
    for n, entry in enumerate(data["entries"]):
        if isinstance(entry, dict):
            unset = [f for f in A_PERSONS if entry.get(f) == ""]
            if unset:
                found.append("{}: no {} yet".format(entry.get("name") or "entry {}".format(n + 1), " or ".join(unset)))
    return found


def problems(root, data):
    """What makes the file wrong. An out-of-date review, or what waits on a person, isn't one."""
    found = []
    categories = data.get("categories")
    if not isinstance(categories, list) or not all(isinstance(c, str) and c.strip() for c in categories):
        found.append('reviews.json needs a "categories" list of names, empty until a person sets them')
        categories = []
    names = set()
    for n, entry in enumerate(data["entries"]):
        if not isinstance(entry, dict):
            found.append("entry {} isn't an object".format(n + 1))
            continue
        name = entry.get("name") or "entry {}".format(n + 1)
        if name in names:
            found.append("{}: named twice".format(name))
        names.add(name)
        for field in FIELDS:
            value = entry.get(field)
            if field in A_PERSONS and value == "":
                continue
            if not isinstance(value, str) or not value.strip():
                found.append("{}: no {}".format(name, field))
        if isinstance(entry.get("category"), str) and entry["category"] and entry["category"] not in categories:
            found.append("{}: category {!r} isn't one of the categories: {}".format(
                name, entry["category"], ", ".join(categories) or "none listed"))
        if local(entry) and entry.get("folder") and entry["folder"] != "extensions/{}".format(entry.get("name")):
            found.append("{}: folder should be extensions/{}".format(name, entry.get("name")))
        given = [f for f in REVIEW if entry.get(f)]
        if given and len(given) != len(REVIEW):
            found.append("{}: a review needs all of {}".format(name, ", ".join(REVIEW)))
        if entry.get("commit") and not SHA.fullmatch(str(entry["commit"])):
            found.append("{}: commit isn't a full commit id".format(name))
    folders = root / "extensions"
    for folder in sorted(p.name for p in folders.iterdir() if p.is_dir()) if folders.is_dir() else []:
        if not any(isinstance(e, dict) and local(e) and e.get("name") == folder for e in data["entries"]):
            found.append("extensions/{} has no entry".format(folder))
    return found


def record(root, name, by, commit=None):
    if not LOGIN.fullmatch(by):
        raise Refused("{!r} isn't a GitHub login".format(by))
    data = load(root)
    entry = next((e for e in data["entries"] if isinstance(e, dict) and e.get("name") == name), None)
    if entry is None:
        raise Refused("reviews.json has no entry named {}".format(name))
    unset = [f for f in A_PERSONS if not entry.get(f)]
    if unset:
        raise Refused("{} has no {} yet: a person sets that in reviews.json before it's reviewed".format(
            name, " or ".join(unset)))
    if local(entry):
        if commit:
            raise Refused("{} is reviewed at this checkout's HEAD: leave out --commit".format(name))
        status = git(root, "status", "--porcelain", "--", entry["folder"])
        if status.returncode != 0:
            raise Refused("git status failed: {}".format(status.stderr.strip()))
        if status.stdout.strip():
            raise Refused("{} has uncommitted changes, so HEAD isn't what was reviewed:\n{}".format(
                entry["folder"], status.stdout.rstrip()))
        head = git(root, "rev-parse", "--verify", "HEAD^{commit}")
        if head.returncode != 0:
            raise Refused("this checkout has no commit to record")
        commit = head.stdout.strip()
    elif not commit or not SHA.fullmatch(commit):
        raise Refused("{} is in {}: give its reviewed commit's full id with --commit".format(name, entry.get("repo")))
    entry["commit"] = commit
    entry["reviewed_by"] = by
    entry["reviewed_on"] = datetime.date.today().isoformat()
    save(root, data)
    return entry


def listed(root, data):
    return [e for e in data["entries"] if isinstance(e, dict) and reviewed(e)
            and (not local(e) or changed(root, e) is None)]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Which extensions a person has reviewed, and at which commit")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="the repo holding reviews.json (default: this one)")
    commands = parser.add_subparsers(dest="command", required=True)
    rec = commands.add_parser("record", help="Record your review of one extension (a person, never an agent)")
    rec.add_argument("name")
    rec.add_argument("--by", required=True, help="your GitHub login")
    rec.add_argument("--commit", help="for an entry from another repo: the full id of the commit you reviewed")
    commands.add_parser("list", help="Print the reviews that still hold, as JSON")
    commands.add_parser("check", help="Check reviews.json, and name each review that's out of date")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "record":
            entry = record(root, args.name, args.by, args.commit)
            print("recorded {} at {} by {} on {}".format(entry["name"], entry["commit"], entry["reviewed_by"],
                                                         entry["reviewed_on"]))
        elif args.command == "list":
            print(json.dumps(listed(root, load(root)), indent=2, ensure_ascii=False))
        else:
            data = load(root)
            for entry in data["entries"]:
                if isinstance(entry, dict) and reviewed(entry) and local(entry) and entry.get("folder"):
                    why = changed(root, entry)
                    if why:
                        print("{}: {}".format(entry.get("name"), why))
            for what in waiting(data):
                print("waiting on a person: " + what)
            found = problems(root, data)
            for problem in found:
                print("ERROR " + problem, file=sys.stderr)
            if found:
                return 1
            done = sum(1 for e in data["entries"] if reviewed(e))
            print("reviews.json is sound: {} entries, {} reviewed".format(len(data["entries"]), done))
    except Refused as e:
        print("ERROR {}".format(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
