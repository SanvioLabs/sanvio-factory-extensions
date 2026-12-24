#!/usr/bin/env python3
"""Check each extension and run its tests inside a skeleton, as a factory that turned it on has them.

    python3 tests/in_skeleton.py SKELETON [name ...]     every extension, or the ones named

SKELETON is a clone of sanvio-factory-skeleton to copy the files into, so use one you can throw away.
CI runs this. A new folder under extensions/ needs no change here or in CI. Python 3.9+.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Released at the top of this repo before extensions/ existed. A factory made then looks for them there, so a copy
# of each extension.json stays, and it names the files where they are now.
OLD_PLACES = ("azure-devops", "projects")


def problems(folder, found, check_to):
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
    for item in found["files"]:
        check_to(item["to"])
    if not any(item["to"].startswith("tests/test_") for item in found["files"]):
        wrong.append("it has no tests")
    if folder.name in OLD_PLACES:
        old = ROOT / folder.name / "extension.json"
        if not old.is_file() or old.read_bytes() != (folder / "extension.json").read_bytes():
            wrong.append("{0}/extension.json has to be a copy of extensions/{0}/extension.json".format(folder.name))
    return wrong


def main(argv):
    if not argv or argv[0].startswith("-"):
        sys.exit(__doc__)
    skeleton = Path(argv[0]).resolve()
    sys.path.insert(0, str(skeleton / "scripts"))
    import extensions  # the skeleton's own, so an extension.json is read as a factory reads it
    folders = sorted(path.parent for path in (ROOT / "extensions").glob("*/extension.json"))
    unknown = set(argv[1:]) - {folder.name for folder in folders}
    if unknown or not folders:
        sys.exit("no such extension: {}".format(", ".join(sorted(unknown)) or "extensions/ holds none"))
    failed = []
    for folder in folders:
        if argv[1:] and folder.name not in argv[1:]:
            continue
        print("== " + folder.name, flush=True)
        found = extensions.read_extension((folder / "extension.json").read_text(encoding="utf-8"))
        wrong = problems(folder, found, extensions.check_to)
        if wrong:
            print("\n".join(wrong), flush=True)
            failed.append(folder.name)
            continue
        for item in found["files"]:
            to = skeleton / item["to"]
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(ROOT / item["from"]), str(to))
        tests = [item["to"][:-len(".py")].replace("/", ".") for item in found["files"]
                 if item["to"].startswith("tests/test_")]
        if subprocess.run([sys.executable, "-m", "unittest", "-v"] + tests, cwd=str(skeleton)).returncode:
            failed.append(folder.name)
    if failed:
        sys.exit("failed: " + ", ".join(failed))


if __name__ == "__main__":
    main(sys.argv[1:])
