"""What a person's own Claude Code and Codex sessions used, from the files those tools keep (SPEC-018).

It's off until ./factory usage sessions on, which writes when to .loop/usage-sessions.json, in this clone and never
committed. From then on usage.py asks own() for records in the loop's shape, with "who": "me". It reads only sessions
a person held in this factory's folder or below it, and only what they used after that time. It takes counts, the
model, the session's id, the folder, the time and how it was started, and nothing anyone typed or was told.

A session nobody was sitting at (claude -p, codex exec) isn't a person's own. That leaves out the loop's too, even one
that was stopped before it said its id.

Neither tool promises its file format. A file that can't be read is counted as skipped.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

COUNTS = ("input", "cache_read", "cache_write", "output")
CODEX = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
NAME = re.compile(r"[\w.:/@\[\]-]{1,120}")
STATE = "usage-sessions.json"
SHAPE = "%Y-%m-%dT%H:%M:%SZ"


def turned_on(root):
    """When it was turned on in this clone, or None."""
    try:
        since = json.loads((Path(root) / ".loop" / STATE).read_text(encoding="utf-8")).get("since")
        return datetime.strptime(since, SHAPE).strftime(SHAPE)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def turn(root, on, now=None):
    """Turn it on from now, or off. On twice keeps the first time."""
    path = Path(root) / ".loop" / STATE
    if not on:
        path.unlink(missing_ok=True)
    elif not turned_on(root):
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"since": (now or datetime.now(timezone.utc)).strftime(SHAPE)}) + "\n",
                        encoding="utf-8")


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10 ** 15 else None


def real(path):
    return os.path.normcase(os.path.realpath(str(path)))


def within(folder, places):
    """Whether folder is one of places or below one."""
    folder = real(folder)
    return any(folder == place or folder.startswith(place.rstrip(os.sep) + os.sep) for place in places)


def worktrees(root):
    """Where the loop builds. A session there is the loop's, even one that ended before it said its id."""
    root = Path(root)
    try:
        chosen = json.loads((root / "loop.json").read_text(encoding="utf-8")).get("worktree_dir")
    except (OSError, ValueError, AttributeError):
        chosen = None
    return [real(Path(chosen).expanduser() if chosen and isinstance(chosen, str)
                 else Path.home() / ".sanvio-loop" / Path(os.path.realpath(root)).name)]


class Own:
    """The records found so far, one for each session, model and day."""

    def __init__(self, root, since, taken):
        self.places, self.loops, self.since = [real(root)], worktrees(root), since
        self.taken, self.rows, self.skipped = {str(session).lower() for session in taken}, {}, 0

    def mine(self, folder):
        return isinstance(folder, str) and within(folder, self.places)

    def add(self, agent, session, model, when, counts, hour=None):
        row = self.rows.setdefault((agent, session, model, when[:10]), dict(
            {"v": 1, "time": when, "who": "me", "session": session, "repo": None, "issue": None, "round": None,
             "step": None, "agent": agent, "model": model}, **dict.fromkeys(COUNTS, 0),
            reported_usd=None, credits=None, seconds=None, ok=None))
        row["time"] = max(row["time"], when)
        for name, value in counts.items():
            row[name] += value
        if hour is not None:
            row["cache_write_1h"] = row.get("cache_write_1h", 0) + hour

    def files(self, found):
        """The files changed since it was turned on, oldest first, so a copied message counts where it was said."""
        aged = []
        for path in found:
            try:
                changed = path.stat().st_mtime
            except OSError:
                self.skipped += 1
                continue
            if datetime.fromtimestamp(changed, timezone.utc).strftime(SHAPE) >= self.since:
                aged.append((changed, str(path), path))
        return [path for _, _, path in sorted(aged)]


def moment(value):
    """A file's own time, such as 2026-12-25T18:04:11.123Z, in the records' shape, or None."""
    try:
        return datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S").strftime(SHAPE)
    except (TypeError, ValueError):
        return None


def rows(path, *words):
    """Each line of path that holds one of words and is a JSON object. Any other line isn't looked at."""
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if any(word in line for word in words):
                try:
                    found = json.loads(line)
                except (ValueError, RecursionError):  # such as the last line of a session still being written
                    continue
                if isinstance(found, dict):
                    yield found


def started(paths):
    """(where a session began, how it was started) from the first line that names a folder, in the first of paths with
    one."""
    for path in paths:
        try:
            for row in rows(path, '"cwd"'):
                if isinstance(row.get("cwd"), str):
                    return row["cwd"], str(row.get("entrypoint"))
        except OSError:
            pass
    return None, ""


def claude(own, home):
    """Claude Code names a session's folder after where it started, so files from elsewhere are never opened, but for a
    folder beside this one whose name starts the same: there a file is opened as far as the line that says where it
    began. A message is written once for each part of it, and again in a session that carries on from another."""
    named = re.sub(r"[^a-z0-9]", "-", own.places[0].lower())[:200]  # it shortens a longer one
    folders = [folder for folder in home.glob("projects/*") if folder.name.lower().startswith(named)]
    messages, theirs = {}, {}  # theirs: for each session, None when it isn't from here, else whether it's a person's
    for path in own.files([path for folder in folders for shape in ("*.jsonl", "*/subagents/**/*.jsonl")
                           for path in folder.glob(shape)]):
        helper = "subagents" in path.parts[-6:]
        session = path.parts[len(home.parts) + 2] if helper else path.stem
        if session not in theirs:
            folder, how = started([path.parents[len(path.parts) - len(home.parts) - 3] / (session + ".jsonl"), path])
            theirs[session] = (session.lower() not in own.taken and not how.startswith("sdk")
                               and not within(folder, own.loops)) if own.mine(folder) else None
        if theirs[session] is None:
            continue
        unread = False
        try:
            for row in rows(path, '"assistant"'):
                if row.get("type") != "assistant":
                    continue
                message = row.get("message")
                used = message.get("usage") if isinstance(message, dict) else None
                when = moment(row.get("timestamp"))
                counts = [count(used.get(name)) for name in ("input_tokens", "cache_read_input_tokens",
                          "cache_creation_input_tokens", "output_tokens")] if isinstance(used, dict) else [None]
                if None in counts or not when or not isinstance(message.get("id"), str):
                    unread = True
                    continue
                if not theirs[session]:  # one a person's session copied is still the loop's
                    messages[message["id"]] = None
                    continue
                model = message.get("model")
                if when < own.since or not isinstance(model, str) or not NAME.fullmatch(model):  # <synthetic> is no model
                    continue
                split = used.get("cache_creation")
                hour = count(split.get("ephemeral_1h_input_tokens")) if isinstance(split, dict) else None
                new = (session, model, when, counts, counts[2] if hour is None else hour)
                old = messages.setdefault(message["id"], new)
                if old and (old[0] == session and counts[3] > old[3][3]):
                    messages[message["id"]] = new
        except OSError:
            unread = True
        own.skipped += unread and theirs[session]
    for session, model, when, counts, hour in filter(None, messages.values()):
        own.add("claude", session, model, when, dict(zip(COUNTS, counts)), hour)


def codex(own, home):
    """Codex gives a session's totals so far after each answer, so each step up is what that answer used."""
    for path in own.files(home.glob("sessions/*/*/*/rollout-*.jsonl")):
        try:
            with path.open(encoding="utf-8", errors="replace") as lines:
                first = json.loads(lines.readline())
            about = first["payload"]
            if first["type"] != "session_meta" or not isinstance(about["cwd"], str) or not isinstance(about["id"], str):
                raise ValueError
            if not own.mine(about["cwd"]) or within(about["cwd"], own.loops) or about.get("source") == "exec" \
                    or about.get("originator") == "codex_exec" or {str(about.get(key)).lower() for key in ("id", "session_id")} & own.taken:
                continue
            model, last, steps = None, dict.fromkeys(CODEX, 0), []
            for row in rows(path, '"turn_context"', '"token_count"'):
                body = row.get("payload")
                if not isinstance(body, dict):
                    continue
                if row.get("type") == "turn_context":
                    given = body.get("model")
                    model = given if isinstance(given, str) and NAME.fullmatch(given) else None
                info = body.get("info") if body.get("type") == "token_count" else None
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                when = moment(row.get("timestamp"))
                if info is None:
                    continue
                now = {name: count(total.get(name, 0 if name == "cache_write_input_tokens" else None)) for name in CODEX}
                if not when or None in now.values():
                    raise ValueError
                step = {name: max(0, now[name] - last[name]) for name in CODEX}
                last = now
                if when >= own.since and any(step.values()):
                    fresh, cached, written, out = (step[name] for name in CODEX)
                    steps.append((model, when, {"input": max(0, fresh - cached - written), "cache_read": cached,
                                                "cache_write": written, "output": out}))
            for model, when, counts in steps:
                own.add("codex", about["id"], model, when, counts)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            own.skipped += 1


def own(root, taken, home=None):
    """([record], files that couldn't be read) for this person's own sessions, or ([], 0) when it's off. taken holds the
    session ids the loop recorded, which are left out."""
    since = turned_on(root)
    if not since:
        return [], 0
    home = Path(home or Path.home())
    found = Own(root, since, taken)
    claude(found, Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude"))
    codex(found, Path(os.environ.get("CODEX_HOME") or home / ".codex"))
    return list(found.rows.values()), found.skipped
