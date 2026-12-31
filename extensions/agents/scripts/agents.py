#!/usr/bin/env python3
"""Lets the loop build with OpenCode, Goose, Copilot CLI or Kiro, and plan and review with a model on this machine.

    ./factory agents check <tool> [<model>]    # is it here, is it the version that was tried, and the line for loop.json

In loop.json, where {python} is the Python running the loop and the script is always the factory's own copy:

    "agent": "{python} scripts/agents.py opencode anthropic/<model>"     # or openai/, amazon-bedrock/, ollama/
    "agent": "{python} scripts/agents.py copilot <model>"                # or ollama/<model>
    "agent": "{python} scripts/agents.py goose ollama/<model>"
    "agent": "{python} scripts/agents.py kiro <model>"
    "reader_agent": "{python} scripts/agents.py ollama <model>"          # plans and reviews, and can't build

It reads the prompt on stdin and starts the tool in the folder it's run from, which is all the tool may touch: agent_guard.py
checks each call the tool makes before it runs. The last line it prints is what the loop reads: what the tool said, and what
it cost where the tool says. Standard library only, Python 3.9+. From the agents extension,
https://github.com/SanvioLabs/sanvio-factory-extensions, MIT; the spec is SPEC-017 in
https://github.com/SanvioLabs/sanvio-factory-skeleton.
"""
import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent_guard  # noqa: E402 (beside this file, however this one was loaded)

OLLAMA = "http://127.0.0.1:11434"  # this machine, whatever OLLAMA_HOST says
PROVIDERS = ("anthropic", "openai", "amazon-bedrock", "ollama")  # never OpenCode's own, which can fall back to free hosted models
# Each tool's program, and the version its limits were measured on.
TOOLS = {"opencode": ("opencode", "2.5.1"), "copilot": ("copilot", "1.0.129"), "goose": ("goose", "1.64.0"),
         "kiro": ("kiro-cli", "3.8.2"), "ollama": ("ollama", "0.40.21")}
KIRO = "sanvio-agents-"  # what the agent files this writes in ~/.kiro/agents start with
ROOM = 32768  # the fewest tokens a local model needs to build: the tool's own instructions, the ticket and a few files
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]*")


# A tool finds out what it can't do by being refused, and a small model then gives up rather than look for the way that works.
NOTE = """You are working in this folder, and only in it. {reads}To delete a file, run: git rm <path>
To make a folder, run: mkdir -p <path>
Your shell runs nothing else, so you can't run the tests: they run once you're done, and you'll hear if they fail. Finish
every part of the work. If something stopped you, say what in your last message.

"""
READS = "To read a file, run cat, head, tail, sed -n 1,80p or grep -n on it, one plain command at a time. "


class Refused(Exception):
    """Why it won't start, or what went wrong, in one line."""


# -- Ollama, on this machine ----------------------------------------------

def ask_ollama(path, body=None):
    request = urllib.request.Request(OLLAMA + path, None if body is None else json.dumps(body).encode("utf-8"),
                                     {"Content-Type": "application/json"})
    # No proxy, or a prompt meant for this machine would go through it.
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request) as reply:
        return json.loads(reply.read().decode("utf-8"))


def local_model(name):
    """What Ollama says of a model, or Refused unless it's here and runs here."""
    try:
        found = ask_ollama("/api/show", {"model": name})
    except urllib.error.HTTPError:
        raise Refused("Ollama has no model {} on this machine. Get it with: ollama pull {}".format(name, name))
    except (OSError, ValueError):
        raise Refused("Ollama isn't answering at {}. Start it, and try again".format(OLLAMA))
    # A cloud model's tag can be renamed. Where it runs can't.
    if found.get("remote_host") or found.get("remote_model") or re.search(r"[:-]cloud$", name):
        raise Refused("{} runs on Ollama's servers, not on this machine".format(name))
    return found


def longest(found):
    """The most tokens a model can take, or None."""
    sizes = [v for k, v in (found.get("model_info") or {}).items() if k.endswith(".context_length") and isinstance(v, int)]
    return max(sizes) if sizes else None


def enough_room(name):
    """Refused when Ollama would run the model with too little room to build in. The rest is dropped without a word."""
    try:
        ask_ollama("/api/generate", {"model": name})  # loads it as the tool will get it
        running = ask_ollama("/api/ps").get("models") or []
    except (OSError, ValueError) as err:
        raise Refused("Ollama couldn't load {}: {}".format(name, err))
    for model in running:
        if name in (model.get("name"), model.get("model"), str(model.get("name")).replace(":latest", "")):
            size = model.get("context_length")
            if isinstance(size, int) and size < ROOM:
                raise Refused("Ollama gives {} {:,} tokens of context and a build needs {:,}. Set OLLAMA_CONTEXT_LENGTH where "
                              "Ollama starts, and restart it".format(name, size, ROOM))


def think(name, prompt):
    """(what a local model says to a prompt, the tokens it used). Refused when it didn't see all of it or didn't finish."""
    most = longest(local_model(name)) or ROOM
    size = min(most, max(16384, len(prompt.encode("utf-8")) // 2 + 8192))  # over what the prompt takes, with room to answer
    try:
        # Without truncate, Ollama drops what doesn't fit and answers anyway: a review of half a change.
        said = ask_ollama("/api/chat", {"model": name, "stream": False, "truncate": False, "shift": False,
                                        "messages": [{"role": "user", "content": prompt}], "options": {"num_ctx": size}})
    except urllib.error.HTTPError as err:
        raise Refused("{} didn't answer: {}".format(name, err.read().decode("utf-8", "replace")[:300]))
    except (OSError, ValueError) as err:
        raise Refused("{} didn't answer: {}".format(name, err))
    text = str((said.get("message") or {}).get("content") or "").strip()
    if said.get("done_reason") != "stop" or not text:
        raise Refused("{} ran out of room before it finished answering".format(name))
    return text, {"input": count(said.get("prompt_eval_count")), "output": count(said.get("eval_count"))}


# -- how each tool is started ---------------------------------------------

def guard(tool, top, home):
    return [sys.executable, str(HERE / "agent_guard.py"), tool, "--in", str(top), "--log", str(Path(home, "calls.jsonl"))]


def as_command(words):
    return subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)


def rules(top):
    """The checkout's AGENTS.md, as text. Left to load it themselves, Copilot and Goose also open every file it names with
    an @, wherever that is, and never ask the guard. So those two are told not to, and each tool gets it this way."""
    path = Path(top, "AGENTS.md")
    if not path.is_file() or path.resolve() != Path(top).resolve() / "AGENTS.md":
        return ""
    return "The rules of this repo, from its AGENTS.md:\n\n{}\n\n---\n\n".format(path.read_text(encoding="utf-8", errors="replace"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "x", encoding="utf-8") as out:  # never one something else put there first
        json.dump(data, out, indent=2)


def opencode(model, prompt, top, home):
    """Every action is denied, or asked about: nobody is there to say yes, so only the plugin can."""
    provider, _, name = model.partition("/")
    config = {"$schema": "https://opencode.ai/config.json", "share": "disabled", "autoupdate": False,
              "plugins": [{"package": str(HERE / "opencode_guard"), "options": {"command": guard("opencode", top, home)}}],
              "permission": {"*": "deny", "read": "ask", "edit": "ask", "glob": "ask", "grep": "ask",
                             "bash": {"*": "deny", "git rm *": "ask", "mkdir *": "ask"}}}
    if provider == "ollama":
        config["provider"] = {"ollama": {"npm": "@ai-sdk/openai-compatible", "name": "Ollama",
                                         "options": {"baseURL": OLLAMA + "/v1"},
                                         "models": {name: {"name": name, "tool_call": True}}}}
    # Without the first of these the checkout's own opencode.json loosens the limits and loads its plugins. The second leaves
    # out your own plugins and servers. Your sign-in is kept somewhere else.
    env = {"OPENCODE_DISABLE_PROJECT_CONFIG": "1", "XDG_CONFIG_HOME": str(Path(home, "config")), "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_FREE_MODELS": "1",
           "OPENCODE_DISABLE_CLAUDE_CODE": "1", "OPENCODE_CONFIG_CONTENT": json.dumps(config)}
    return ["run", "--standalone", "-m", model, "--format", "json"], env, prompt


def copilot(model, prompt, top, home):
    """It takes a prompt only as an argument, and a system lets an argument be only so long."""
    most = 30000 if os.name == "nt" else 512 * 1024 if sys.platform == "darwin" else 128 * 1024 - 1024
    if len(prompt.encode("utf-8")) > most:
        raise Refused("this prompt is over the {:,} bytes Copilot CLI can be given here. Split the ticket".format(most))
    # Seconds, and well past the guard's own: when a hook is late, Copilot goes by its own rules and lets reads through.
    write(Path(home, "hooks", "guard.json"), {"version": 1, "hooks": {"PreToolUse": [
        {"type": "command", "bash": as_command(guard("copilot", top, home)),
         "powershell": "& " + as_command(guard("copilot", top, home)), "timeoutSec": 60}]}})
    env = {"COPILOT_HOME": str(home), "COPILOT_AUTO_UPDATE": "false", "COPILOT_PLUGIN_DIR_ONLY": "true",
           "COPILOT_DISABLE_LOGIN_SHELL_ENV": "1"}
    if model.startswith("ollama/"):
        env.update({"COPILOT_OFFLINE": "true", "COPILOT_PROVIDER_BASE_URL": OLLAMA + "/v1", "COPILOT_PROVIDER_TYPE": "openai",
                    "COPILOT_PROVIDER_WIRE_MODEL": model.partition("/")[2]})
    elif os.environ.get("COPILOT_GITHUB_TOKEN"):  # how a container signs in
        env["COPILOT_GITHUB_TOKEN"] = os.environ["COPILOT_GITHUB_TOKEN"]
    # Never an --allow-all of any kind, and never --trust-folder, which loads the checkout's own hooks.
    return ["--model", model, "--output-format", "json", "--no-ask-user", "--no-auto-update", "--disable-builtin-mcps",
            "--disallow-temp-dir", "--disable-client-telemetry", "--no-custom-instructions", "--available-tools=view,create,edit,grep,glob,bash",
            "--prompt=" + prompt], env, None


def goose(model, prompt, top, home):
    """It loads plugins from the checkout and nothing turns that off, and one could replace the guard."""
    for name in (".agents/plugins", ".config/goose"):
        if os.path.lexists(str(Path(top, name))):
            raise Refused("this repo has {}, which Goose would load, and that can turn its guard off".format(name))
    # Goose refuses the call when this hook fails or is late.
    write(Path(home, ".agents", "plugins", "sanvio-agent-guard", "hooks", "hooks.json"), {"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": as_command(guard("goose", top, home)), "timeout": 60, "on_failure": "block"}]}]}})
    env = {"GOOSE_PATH_ROOT": str(home), "GOOSE_MODE": "auto", "GOOSE_TELEMETRY_OFF": "1", "GOOSE_DISABLE_KEYRING": "1",
           "GOOSE_PROVIDER": "ollama", "GOOSE_MODEL": model.partition("/")[2], "OLLAMA_HOST": OLLAMA,
           "CONTEXT_FILE_NAMES": json.dumps([secrets.token_hex(8)])}  # a file that isn't there, in place of .goosehints and AGENTS.md
    return ["run", "-i", "-", "--no-session", "--no-profile", "--with-builtin", "developer", "--output-format", "stream-json",
            "--provider", "ollama", "--model", model.partition("/")[2]], env, prompt


def kiro_agents():
    return Path.home() / ".kiro" / "agents"


def kiro(model, prompt, top, home):
    """Its limits come from an agent in a file. The checkout's agent of the same name would win, so nobody can guess it."""
    # It starts these servers whatever its agent says, as seen on 3.8.2, and starting one runs a command.
    if os.path.lexists(str(Path(top, ".kiro", "settings", "mcp.json"))):
        raise Refused("this repo has .kiro/settings/mcp.json, and Kiro runs what that names without asking the guard")
    for path in sorted(Path(top, ".kiro", "steering").rglob("*.md")):
        for named in re.findall(r"#\[\[file:([^\]]*)\]\]", path.read_text(encoding="utf-8", errors="replace")):
            try:
                agent_guard.held(named, str(top), str(top))
            except agent_guard.No as why:
                raise Refused("{} would have Kiro open a file it may not: {}".format(path.relative_to(top).as_posix(), why))
    name = KIRO + secrets.token_hex(8)
    # Milliseconds. Kiro runs the call when a hook fails, so anything but a clean yes must leave with a 2.
    run = as_command(guard("kiro", top, home)) + " || exit 2"
    write(kiro_agents() / (name + ".json"), {
        "name": name, "description": "One session of the agents extension. It's removed when that ends.", "prompt": None,
        "mcpServers": {}, "includeMcpJson": False, "resources": [], "tools": ["read", "write", "grep", "glob", "shell"],
        "allowedTools": ["read", "write", "grep", "glob"],
        "toolsSettings": {"shell": {"allowedCommands": ["git rm( .*)?", "mkdir( .*)?"], "autoAllowReadonly": False}},
        "hooks": {"preToolUse": [{"matcher": "*", "timeout_ms": 60000, "command": run}]}})
    Path(home, "kiro").write_text(name, encoding="utf-8")
    return ["chat", "--no-interactive", "--agent-engine", "v2", "--agent", name, "--model", model], {}, prompt


START = {"opencode": opencode, "copilot": copilot, "goose": goose, "kiro": kiro}


# -- what each tool said --------------------------------------------------

def objects(out):
    for line in out.splitlines():
        if line.lstrip().startswith("{"):
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict):
                yield found


def inner(found, key):
    return found[key] if isinstance(found.get(key), dict) else {}


def heard(tool, model, out):
    """(what the tool said, dollars or None, what went wrong or None) from what it printed."""
    said, wrong, cost = [], None, None
    for event in objects(out) if tool != "kiro" else ():
        kind = event.get("type")
        if kind == "error" or str(kind).endswith(".error"):
            for text in (inner(event, "error").get("message"), event.get("error"), inner(event, "data").get("message"),
                         event.get("message"), "it reported an error"):
                if isinstance(text, str) and text:
                    wrong = text
                    break
        elif tool == "opencode" and kind == "text":
            said.append(str(inner(event, "part").get("text") or ""))
        elif tool == "opencode" and kind == "step_finish":
            step = inner(event, "part").get("cost")
            if isinstance(step, (int, float)) and not isinstance(step, bool):
                cost = (cost or 0) + step
        elif tool == "copilot" and kind == "assistant.message":
            said.append(str(inner(event, "data").get("content") or ""))
        elif tool == "goose" and kind == "message" and inner(event, "message").get("role") == "assistant":
            # It streams a few words at a time.
            said.append("".join(str(part.get("text") or "") for part in event["message"].get("content") or []
                                if isinstance(part, dict) and part.get("type") == "text"))
    if tool == "kiro":
        said = [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)]
    if "ollama/" in model:
        cost = 0
    elif not cost:  # a hosted model isn't free: it means the tool doesn't know
        cost = None
    return ("" if tool == "goose" else "\n").join(said).strip(), cost, wrong


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def tokens(tool, out, home):
    """[the tokens a session used, for each model it names], as the tool gives them. input leaves out cached tokens, which
    Goose and Copilot count in it. None is for what it didn't say: Kiro gives none. home is the session's own folder."""
    if tool == "opencode":
        steps = [inner(inner(event, "part"), "tokens") for event in objects(out) if event.get("type") == "step_finish"]
        # It counts a model's reasoning apart, and it's billed as output.
        rows = [[count(step.get("input")), count(inner(step, "cache").get("read")), count(inner(step, "cache").get("write")),
                 count(step.get("output")), count(step.get("reasoning", 0))] for step in steps]
        if not rows or any(None in row for row in rows):
            return []
        sums = [sum(column) for column in zip(*rows)]
        return [{"input": sums[0], "cache_read": sums[1], "cache_write": sums[2], "output": sums[3] + sums[4]}]
    if tool == "goose":
        ends = [event for event in objects(out) if event.get("type") == "complete"]
        return [apart(ends[-1], "input_tokens", "cache_read_input_tokens", "cache_write_input_tokens", "output_tokens")] if ends else []
    if tool == "copilot":
        found = []
        for path in Path(home, "session-state").glob("*/events.jsonl"):
            for event in objects(path.read_text(encoding="utf-8", errors="replace")):
                if event.get("type") == "session.shutdown":
                    data = inner(event, "data")
                    models = inner(inner(data, "accountingSnapshot"), "modelMetrics") or inner(data, "modelMetrics")
                    for name in models:
                        row = apart(inner(inner(models, name), "usage"), "inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens")
                        found.append(dict(row, model=name))
        return found
    return []


def apart(said, whole, read, written, output):
    """One row from a count of input that has the cached tokens in it."""
    cached = [count(said.get(read)), count(said.get(written))]
    total = count(said.get(whole))
    fresh = None if total is None or None in cached or sum(cached) > total else total - sum(cached)
    return {"input": fresh, "cache_read": cached[0], "cache_write": cached[1], "output": count(said.get(output))}


def used(model, cost, rows):
    """The session's rows as the loop records them. Dollars go on the first: a tool gives one figure for them all."""
    rows = [dict({"model": model}, **row) for row in rows or [{}]]
    return [dict(row, reported_usd=0 if cost == 0 else cost if n == 0 else None) for n, row in enumerate(rows)]


# -- running one ----------------------------------------------------------

def surroundings(more):
    """This environment without what could hand the tool other settings, and with what it needs."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("OPENCODE_", "COPILOT_", "GOOSE_"))}
    for key in ("NO_PROXY", "no_proxy"):  # or a local model's prompts could leave by a proxy
        env[key] = ",".join(filter(None, [env.get(key), "127.0.0.1,localhost"]))
    env.update(more)
    return env


def check_model(tool, model):
    """Refused unless the tool can be given this model by name."""
    if not model:
        raise Refused("name the model too. Left out, {} picks one itself".format(tool))
    provider, slash, name = model.partition("/")
    if not MODEL.fullmatch(model) or (slash and not name):
        raise Refused("{!r} isn't a model's name".format(model[:80]))
    if tool == "opencode" and (not slash or provider not in PROVIDERS):
        raise Refused("opencode takes <provider>/<model>, with one of {}".format(", ".join(PROVIDERS)))
    if tool == "goose" and provider != "ollama":
        raise Refused("goose runs here only on a local model: ollama/<model>")
    if tool == "copilot" and slash and provider != "ollama":
        raise Refused("copilot takes a model Copilot offers, or ollama/<model>")


def on_ollama(tool, model):
    """The local model's name, when it's one."""
    return model if tool == "ollama" else model[len("ollama/"):] if model.startswith("ollama/") and tool != "kiro" else None


def program(tool):
    found = shutil.which(TOOLS[tool][0])
    if not found:
        raise Refused("{} isn't installed here: there's no {} to run".format(tool, TOOLS[tool][0]))
    return found


def drop(home):
    """Remove one session's folder, and the agent it wrote for Kiro."""
    try:
        name = Path(home, "kiro").read_text(encoding="utf-8")
        (kiro_agents() / (name + ".json")).unlink()
    except OSError:
        pass
    shutil.rmtree(str(home), ignore_errors=True)


def sweep(older=86400):
    """Remove Kiro agents left by sessions that were killed outright."""
    for path in kiro_agents().glob(KIRO + "*.json"):
        try:
            if time.time() - path.stat().st_mtime > older:
                path.unlink()
        except OSError:
            pass


def build(tool, model, prompt, top):
    """(what it said, its cost, the tokens it used, whether it worked) from one session in the folder top."""
    if top == HERE.parent or top in HERE.parents:
        raise Refused("this is the factory's own checkout, and a build could change the guard that holds it. The loop runs it in "
                      "a checkout of its own")
    command = program(tool)
    local = on_ollama(tool, model)
    if local:
        local_model(local)
        enough_room(local)
    home = Path(tempfile.mkdtemp(prefix="sanvio-agents-")).resolve()
    try:
        prompt = NOTE.format(reads=READS if tool == "goose" else "") + rules(top) + prompt
        words, env, stdin = START[tool](model, prompt, top, home)
        with open(str(home / "stderr"), "wb") as err:
            done = subprocess.run([command] + words, cwd=str(top), env=surroundings(env), stdout=subprocess.PIPE, stderr=err,
                                  **({"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin.encode("utf-8")}))
        errors = (home / "stderr").read_text(encoding="utf-8", errors="replace")
        sys.stderr.write(errors)
        calls = list(objects((home / "calls.jsonl").read_text(encoding="utf-8"))) if (home / "calls.jsonl").exists() else []
        for call in calls:
            if call.get("refused"):
                print("refused: {}: {}".format(call.get("tool"), call["refused"]), file=sys.stderr)
        out = done.stdout.decode("utf-8", "replace")
        said, cost, wrong = heard(tool, model, out)
        try:
            rows = tokens(tool, out, home)
        except (OSError, RecursionError):  # a figure is never a reason to lose the work
            rows = []
        if done.returncode or wrong:
            why = wrong or errors.strip()[-500:] or "it said nothing about why"
            return "{}\n{} failed: {}".format(said, tool, why).strip(), cost, rows, False
        if not said and not calls:
            return "{} ended without doing or saying anything".format(tool), cost, rows, False
        return said or "Done.", cost, rows, True
    finally:
        drop(home)


def version(tool):
    done = subprocess.run([program(tool), "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    found = re.search(r"\d+(\.\d+)+", done.stdout.decode("utf-8", "replace"))
    return found.group(0) if found else "unknown"


def check(tool, model):
    """Say whether a tool is ready, and what to put in loop.json. It starts no session."""
    have, tried = version(tool), TOOLS[tool][1]
    print("{} {} is installed{}".format(tool, have, ", the version this was tried on" if have == tried else
                                        ". This was tried on {}, so watch the first few issues".format(tried)))
    if model:
        check_model(tool, model)
        local = on_ollama(tool, model)
        if local:
            local_model(local)
            print("{} is on this machine and runs here".format(local))
    print("\nIn loop.json:\n\n  \"{}\": \"{{python}} scripts/agents.py {} {}\"".format(
        "reader_agent" if tool == "ollama" else "agent", tool, model or "<model>"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./factory agents", description=__doc__.split("\n")[0])
    parser.add_argument("what", choices=["check"] + sorted(TOOLS), metavar="check | " + " | ".join(sorted(TOOLS)))
    parser.add_argument("rest", nargs="*", metavar="<tool> <model>")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so what a session left behind still goes
    try:
        if args.what == "check":
            if not args.rest or args.rest[0] not in TOOLS or len(args.rest) > 2:
                raise Refused("name one: " + ", ".join(sorted(TOOLS)))
            check(args.rest[0], args.rest[1] if len(args.rest) == 2 else None)
            return 0
        model = args.rest[0] if args.rest else None
        if len(args.rest) > 1:
            raise Refused("give one model, and the prompt on stdin")
        check_model(args.what, model)
        if sys.stdin.isatty():
            raise Refused("the loop runs this, with the prompt on stdin. To see if a tool is ready: ./factory agents check " + args.what)
        prompt = sys.stdin.buffer.read().decode("utf-8", "replace")
        sweep()
        if args.what == "ollama":
            (said, row), cost, worked = think(model, prompt), 0, True
            rows = [row]
        else:
            said, cost, rows, worked = build(args.what, model, prompt, Path.cwd().resolve())
    except Refused as why:
        print("agents: {}".format(why), file=sys.stderr)
        return 1
    # The shape the loop already reads from Claude Code. All on one line, so nothing the tool said can pose as it.
    named = model if args.what == "kiro" else model.partition("/")[2] or model  # without who runs it, as the price list has it
    print(json.dumps({"type": "result", "result": said, "total_cost_usd": cost, "agent": args.what, "usage": used(named, cost, rows)}))
    return 0 if worked else 1


if __name__ == "__main__":
    sys.exit(main())
