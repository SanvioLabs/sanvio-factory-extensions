#!/usr/bin/env python3
"""Check each extension and run its tests inside a skeleton, as a factory that turned it on has them.

    python3 tests/in_skeleton.py SKELETON [name ...]               every extension, or the ones named
    python3 tests/in_skeleton.py SKELETON --changed-since=COMMIT   the ones changed since then, and what depends on them

SKELETON is a clone of sanvio-factory-skeleton to copy the files into, so use one you can throw away.
CI runs this. A new folder under extensions/ needs no change here or in CI. Python 3.9+.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Files no extension's tests depend on. A change to any other file outside extensions/ tests every extension.
APART = {"CHANGELOG.md", "LICENSE", "README.md", "SECURITY.md", "reviews.json", "tests/reviews.py", "tests/test_reviews.py",
         "tests/test_release.py", "tests/test_in_skeleton.py", ".github/release.py", ".github/workflows/release.yml",
         ".github/workflows/staging-issues.yml"}
# An extension whose tests use another when it's there, without requiring it: a change to that one tests this one too.
USES = {"security-review": ["evals"]}


def command_problems(folder, found, skeleton):
    """What's wrong with the commands it brings to ./factory, in a skeleton that has one (SPEC-009 there)."""
    if not (skeleton / "factory").is_file():
        return []
    import extensions
    wrong, commands = [], found.get("commands", {})
    try:
        extensions.check_commands(commands, {item["to"] for item in found["files"]})
    except extensions.Refused as why:
        wrong.append(str(why))
    if hasattr(extensions, "check_hooks"):  # from 2027.01
        try:
            extensions.check_hooks(found.get("hooks", {}), {item["to"] for item in found["files"]})
        except extensions.Refused as why:
            wrong.append(str(why))
    if hasattr(extensions, "check_modes"):  # the same
        try:
            extensions.check_modes(found.get("modes", {}))
        except extensions.Refused as why:
            wrong.append(str(why))
    known = json.loads((skeleton / "extensions" / "known.json").read_text(encoding="utf-8")).get(folder.name)
    if known is not None and sorted(known.get("commands", [])) != sorted(commands):
        wrong.append("known.json in the skeleton gives its commands as {}, and extension.json as {}".format(
            sorted(known.get("commands", [])), sorted(commands)))
    # A person is told the command. The older form is named beside 2027.01, hooks and CI run the script, and
    # Windows' py -3 line is for text PowerShell can't pass.
    scripts = "|".join(re.escape(what["script"]) for what in commands.values())
    excused = re.compile(r'2027\.01|"run": |in its CI|^`?py -3 ')
    for path in sorted((folder / "docs").rglob("*.md")) + [folder / "extension.json"] if scripts else []:
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"(python3|py -3) ({})".format(scripts.replace("/", r"[/\\]")), line) and not excused.search(line):
                wrong.append("{} names a script that has a command: {}".format(path.name, line.strip()))
    return wrong


def problems(folder, found, check_to, skeleton):
    """What's wrong with an extension's folder, as a list of sentences."""
    wrong = []
    if found["name"] != folder.name:
        wrong.append("its name is {}, not its folder's".format(found["name"]))
    listed = {item["from"] for item in found["files"]}
    held = {path.relative_to(ROOT).as_posix() for path in folder.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store"}
    held.discard((folder / "extension.json").relative_to(ROOT).as_posix())
    wrong += ["{} isn't in its folder".format(path) for path in sorted(listed - held)]
    wrong += ["{} isn't in its extension.json, so no factory would get it".format(path) for path in sorted(held - listed)]
    cores = set(subprocess.run(["git", "ls-files"], cwd=str(skeleton), stdout=subprocess.PIPE, check=True).stdout.decode().split("\n"))
    for item in found["files"]:
        check_to(item["to"])
        if item["to"] in cores:  # `add` refuses to write over a file it didn't bring
            wrong.append("{} is in the skeleton already, so no factory could add this".format(item["to"]))
    wrong += command_problems(folder, found, skeleton)
    if not any(item["to"].startswith("tests/test_") for item in found["files"]):
        wrong.append("it has no tests")
    return wrong


def expanded(found, folder, extensions):
    """extension.json with each folder entry, one ending in /, replaced by every file in it, as when a factory adds it."""
    found["files"] = extensions.expand(found["files"], sorted(
        path.relative_to(ROOT).as_posix() for path in folder.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store"))
    return found


def place(files, skeleton):
    for item in files:
        to = skeleton / item["to"]
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(ROOT / item["from"]), str(to))


def old_folder(root=ROOT):
    """A factory from 2026.12 looks for projects at the root, by name, and always will: it's in the version it has.
    What's there is a copy of the real extension.json, whose paths start at the root, so it brings the same files."""
    old = root / "projects" / "extension.json"
    if old.is_file() and old.read_bytes() == (root / "extensions" / "projects" / "extension.json").read_bytes():
        return []
    return ["projects/extension.json isn't the same as extensions/projects/extension.json: copy it over"]


def changed(since):
    """The names of the extensions changed since a commit, and of those that depend on them, or None for every one."""
    done = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", "--end-of-options", since, "HEAD", "--"],
                          cwd=str(ROOT), stdout=subprocess.PIPE)
    if done.returncode:
        return None
    needs = {path.parent.name: json.loads(path.read_text(encoding="utf-8")).get("requires", []) + USES.get(path.parent.name, [])
             for path in (ROOT / "extensions").glob("*/extension.json")}
    found = set()
    for path in done.stdout.decode("utf-8", "replace").split("\0"):
        parts = path.split("/")
        if parts[0] == "extensions" and len(parts) > 2 and parts[1] in needs:
            found.add(parts[1])
        elif path and path not in APART:
            return None
    while True:
        more = {name for name, need in needs.items() if found & set(need)} - found
        if not more:
            return found
        found |= more


def main(argv):
    if not argv or argv[0].startswith("-"):
        sys.exit(__doc__)
    since = [word.partition("=")[2] for word in argv if word.startswith("--changed-since=")]
    argv = [word for word in argv if not word.startswith("--changed-since=")]
    skeleton = Path(argv[0]).resolve()
    sys.path.insert(0, str(skeleton / "scripts"))
    import extensions  # the skeleton's own, so an extension.json is read as a factory reads it
    folders = sorted(path.parent for path in (ROOT / "extensions").glob("*/extension.json"))
    unknown = set(argv[1:]) - {folder.name for folder in folders}
    if unknown or not folders:
        sys.exit("no such extension: {}".format(", ".join(sorted(unknown)) or "extensions/ holds none"))
    chosen = changed(since[0]) if since and since[0] else None
    if chosen is not None:
        print("testing {}; the other {} are checked, not tested".format(
            ", ".join(sorted(chosen)) or "none", len(folders) - len(chosen)), flush=True)
    failed = old_folder()
    for folder in folders:
        if argv[1:] and folder.name not in argv[1:]:
            continue
        print("== " + folder.name, flush=True)
        found = expanded(extensions.read_extension((folder / "extension.json").read_text(encoding="utf-8")), folder, extensions)
        wrong = problems(folder, found, extensions.check_to, skeleton)
        if wrong:
            print("\n".join(wrong), flush=True)
            failed.append(folder.name)
            continue
        for need in found["requires"]:  # a factory has these on first
            theirs = extensions.read_extension((ROOT / "extensions" / need / "extension.json").read_text(encoding="utf-8"))
            place(expanded(theirs, ROOT / "extensions" / need, extensions)["files"], skeleton)
        place(found["files"], skeleton)
        if chosen is not None and folder.name not in chosen:
            continue  # placed all the same, so the chosen ones' tests find what they find when every one is tested
        tests = [item["to"][:-len(".py")].replace("/", ".") for item in found["files"]
                 if item["to"].startswith("tests/test_")]
        if subprocess.run([sys.executable, "-m", "unittest", "-v"] + tests, cwd=str(skeleton)).returncode:
            failed.append(folder.name)
    if failed:
        sys.exit("failed: " + ", ".join(failed))


if __name__ == "__main__":
    main(sys.argv[1:])
