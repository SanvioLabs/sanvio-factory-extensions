#!/usr/bin/env python3
"""What the loop's agents and your own sessions used, and about what it cost (SPEC-018 in the skeleton).

    ./factory usage                    # the last 30 days, by agent and model
    ./factory usage --issue 12         # each session of one issue
    ./factory usage --by step          # or agent, model, repo, day, issue
    ./factory usage --compare          # the same tokens at each model's prices
    ./factory usage --csv usage.csv    # every line behind the report, to open in a spreadsheet
    ./factory usage prices             # how old the price list is, and which models it lacks
    ./factory usage sessions on        # count your own Claude Code and Codex sessions here too, from now on
    ./factory usage --who me           # only those, or only the loop's with --who loop

It reads the records the loop keeps in .loop/usage.jsonl, for the factory and for each of its projects, and, once
turned on, the files Claude Code and Codex keep of your own sessions (usage_sessions.py). A cost is
"reported" when the agent gave it and "estimated" when it's worked out from usage_prices.json, and a session with
neither is counted as unknown, never as $0. An estimate is what the tokens cost at a provider's standard API price:
on a subscription that isn't a bill. Nothing here opens a connection. Standard library only, Python 3.9+.
docs/usage.md has more.
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import usage_sessions  # noqa: E402 (beside this file)

ROOT = Path(__file__).resolve().parent.parent
PRICES = Path(__file__).resolve().parent / "usage_prices.json"
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
VERSION = 1  # of a record, as the loop writes it
STALE = 60  # days after which the price list gets a warning
COUNTS = ("input", "cache_read", "cache_write", "output")
RATES = COUNTS + ("cache_write_1h",)
GROUPS = ("who", "agent", "model", "repo", "step", "day", "issue")
COLUMNS = ("time", "who", "repo", "issue", "round", "step", "agent", "model", "session") + COUNTS + ("credits", "seconds", "ok")
MAKERS = ("anthropic", "openai", "google")  # a name such as anthropic/claude-x is that maker's own price


class Refused(Exception):
    """What was asked can't be done. Its message is one line for the person."""


def amount(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 10 ** 15 else None


# -- prices --------------------------------------------------------------------


def price_list(root=ROOT):
    """(the list, {model: rates}) with loop.json's usage.prices laid over it."""
    found = json.loads(PRICES.read_text(encoding="utf-8"))
    models = dict(found["models"])
    path = Path(root) / "loop.json"
    if path.exists():
        try:
            own = json.loads(path.read_text(encoding="utf-8")).get("usage", {}).get("prices", {})
            items = list(own.items())
        except (ValueError, AttributeError):
            raise Refused('loop.json can\'t be read, or its "usage" isn\'t {"prices": {"<model>": {...}}}')
        for model, rates in items:
            if not isinstance(rates, dict) or not {"input", "output"} <= set(rates) or not set(rates) <= set(RATES) \
                    or any(amount(rate) is None for rate in rates.values()):
                raise Refused("loop.json's price for {} needs input and output, and can have cache_read, cache_write and "
                              "cache_write_1h, each in dollars for a million tokens".format(model))
            models[model] = rates
    return found, models


def rates_for(model, models):
    """The model's rates, trying its name as given, then without a [..] ending, its maker or its date. Or None."""
    if not model:
        return None
    tries = [model, re.sub(r"\[[^\]]*\]$", "", model)]
    maker, _, rest = tries[-1].partition("/")
    if maker in MAKERS:
        tries.append(rest)
    tries.append(re.sub(r"-(\d{8}|\d{4}-\d\d-\d\d)$", "", tries[-1]))
    return next((models[name] for name in tries if name in models), None)


def longer(record):
    """How many of the tokens written to the cache were for an hour, which Claude charges more for. A record can say.
    Claude Code writes its main session's that way and its helpers' for five minutes, so one that doesn't say is
    taken as all an hour: an estimate that's a little high is safer than one that's low."""
    said, written = amount(record.get("cache_write_1h")), amount(record.get("cache_write")) or 0
    return min(said, written) if said is not None else written if record.get("agent") == "claude" else 0


def at(counts, rates, hour=0):
    """Dollars for the counts, hour of the cache_write ones at the hour's rate. A model with no cached price charges
    those tokens as ordinary input."""
    short = rates.get("cache_write", rates["input"])
    return (sum(counts[name] * rates.get(name, rates["input"]) for name in COUNTS)
            + hour * (rates.get("cache_write_1h", short) - short)) / 1e6


def cost(record, models):
    """(kind, dollars, why): reported, estimated, or unknown with None and the reason."""
    given = amount(record.get("reported_usd"))
    if given is not None:
        return "reported", given, None
    if any(amount(record.get(name)) is None for name in COUNTS):
        return "unknown", None, "{} didn't say what it used".format(record.get("agent") or "an agent")
    rates = rates_for(record.get("model"), models)
    if rates is None:
        return "unknown", None, "no price for {}".format(record.get("model") or "a model with no name")
    return "estimated", at(record, rates, longer(record)), None


# -- records -------------------------------------------------------------------


def clean(found):
    """A record's known fields, each the kind of value it should be, or None. A name with a line break or a colour code
    in it could make the report say something else."""
    kept = {name: amount(found.get(name)) for name in COUNTS + ("cache_write_1h", "reported_usd", "credits", "seconds")}
    for name in ("issue", "round"):
        kept[name] = found.get(name) if isinstance(amount(found.get(name)), int) else None
    for name in ("time", "who", "session", "repo", "step", "agent", "model"):
        value = found.get(name)
        kept[name] = value if isinstance(value, str) and len(value) <= 200 and value.isprintable() else None
    kept["ok"] = found.get("ok") if isinstance(found.get("ok"), bool) else None
    return kept


def files(root):
    state = Path(root) / ".loop"
    return [path for path in [state / "usage.jsonl"] + sorted(state.glob("projects/*/usage.jsonl")) if path.is_file()]


def records(root, days=30, now=None):
    """([record], lines and files that couldn't be read) from the last so many days, oldest first."""
    oldest = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    kept, skipped, taken = [], 0, set()
    for path in files(root):
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    found = json.loads(line)
                except (ValueError, RecursionError):
                    found = None
                if not isinstance(found, dict) or found.get("v") != VERSION or not TIME.fullmatch(str(found.get("time"))):
                    skipped += bool(line.strip())
                    continue
                found = clean(found)
                if found.get("session"):
                    taken.add(found["session"])  # older than asked for too, so it's never taken for a person's
                if found["time"] >= oldest:
                    kept.append(found)
    own, unread = usage_sessions.own(root, taken)
    kept += [record for record in own if record["time"] >= oldest]
    return sorted(kept, key=lambda record: record["time"]), (skipped, unread)


def session(record, number):
    """What tells one session from another. One that gave no ID is its own."""
    return record.get("session") or "line {}".format(number)


# -- saying it -----------------------------------------------------------------


def dollars(value):
    return "${:,.2f}".format(value) if value >= 0.01 or value == 0 else "under $0.01"


def tokens(value):
    for size, letter in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if value >= size:
            return "{:.1f}{}".format(value / size, letter)
    return str(int(value))


def money(kinds):
    """A cost cell or a total from {kind: dollars} and how many sessions are unknown."""
    said = []
    if kinds.get("reported") is not None:
        said.append(dollars(kinds["reported"]) + " reported")
    if kinds.get("estimated") is not None:
        said.append("about " + dollars(kinds["estimated"]) + " estimated")
    if kinds.get("unknown"):
        said.append("{} unknown".format(kinds["unknown"]))
    return ", ".join(said) or "unknown"


class Sum:
    def __init__(self):
        self.sessions, self.unknown, self.kinds, self.counts, self.partial = set(), set(), {}, Counter(), False

    def add(self, key, record, kind, value):
        self.sessions.add(key)
        for name in COUNTS:
            count = amount(record.get(name))
            self.counts[name] += count or 0
            self.partial = self.partial or count is None
        if value is None:
            self.unknown.add(key)
        else:
            self.kinds[kind] = self.kinds.get(kind, 0) + value

    def cells(self):
        missing = "+?" if self.partial else ""
        return [str(len(self.sessions))] + [tokens(self.counts[name]) + missing for name in COUNTS] + [
            money(dict(self.kinds, unknown=len(self.unknown)))]


def table(head, rows, left=1):
    """Lines of a plain table: the first so many columns and the last to the left, the rest to the right."""
    wide = [max(len(row[i]) for row in [head] + rows) for i in range(len(head))]
    return ["  ".join(cell.ljust(wide[i]) if i < left or i == len(row) - 1 else cell.rjust(wide[i])
                      for i, cell in enumerate(row)).rstrip() for row in [head] + rows]


def label(record, group):
    if group == "day":
        return record["time"][:10]
    value = record.get(group)
    if group == "who":
        return "you" if value == "me" else "the loop"
    if group == "issue" and value is not None:
        return "{}#{}".format(record.get("repo") or "", value)
    return "not said" if value is None else str(value)


HEAD = ["input", "cache read", "cache write", "output", "cost"]


def summary(found, models, groups):
    sums, total, why = {}, Sum(), Counter()
    for number, record in enumerate(found):
        kind, value, reason = cost(record, models)
        key = session(record, number)
        for one in (sums.setdefault(tuple(label(record, group) for group in groups), Sum()), total):
            one.add(key, record, kind, value)
        if reason:
            why[reason] += 1
    order = sorted(sums) if groups[-1] == "day" else sorted(
        sums, key=lambda name: (-sum(sums[name].kinds.values()), name))
    print("\n".join(table(list(groups) + ["sessions"] + HEAD, [list(name) + sums[name].cells() for name in order],
                          len(groups))))
    if total.partial:
        print("+? marks a sum where a session didn't say.")
    return total, why


def each(found, models):
    total, why, rows = Sum(), Counter(), []
    for number, record in enumerate(found):
        kind, value, reason = cost(record, models)
        total.add(session(record, number), record, kind, value)
        if reason:
            why[reason] += 1
        one = [tokens(record[name]) if amount(record.get(name)) is not None else "?" for name in COUNTS]
        rows.append([record["time"][:16].replace("T", " "), label(record, "issue"), str(record.get("round") or "-"),
                     label(record, "step") + ("" if record.get("ok") is not False else " (failed)"),
                     label(record, "agent"), label(record, "model")] + one + [
                         "unknown" if value is None else money({kind: value})])
    print("\n".join(table(["time (UTC)", "issue", "round", "step", "agent", "model"] + HEAD, rows, 6)))
    return total, why


def ending(total, why, listed, skipped):
    print("\nTotal: {} session{}, {}.".format(len(total.sessions), "" if len(total.sessions) == 1 else "s",
                                               money(dict(total.kinds, unknown=len(total.unknown)))))
    if "estimated" in total.kinds:
        print("Estimates use standard API prices checked {}. On a subscription they aren't a bill.".format(listed["checked"]))
    if why:
        print("Unknown, so not in the dollars: " + "; ".join(
            "{} ({} line{})".format(reason, count, "" if count == 1 else "s") for reason, count in why.most_common()) + ".")
    unread(skipped)


def unread(skipped):
    lines, sessions = skipped
    if lines:
        print("Skipped {} line{} this version can't read.".format(lines, "" if lines == 1 else "s"))
    if sessions:
        print("{} of your own session files couldn't be read in full, so your own figures may be low.".format(sessions))


def own_sessions(root, turn):
    """What ./factory usage sessions says, after turning it on or off."""
    if turn:
        usage_sessions.turn(root, turn == "on")
    since = usage_sessions.turned_on(root)
    if since:
        print("Your own sessions here count from {} UTC, in this clone only. It reads the files Claude Code and Codex keep "
              "on this machine, for how many tokens and which model, and never what was said.".format(
                  since[:16].replace("T", " ")))
    else:
        print("Your own sessions aren't counted. ./factory usage sessions on counts them from then on.")


def age(listed, today=None):
    days = ((today or date.today()) - date.fromisoformat(listed["checked"])).days
    if days > STALE:
        print("WARN  the price list is {} days old. ./factory update usage brings a newer one, if there is one, and "
              "loop.json can correct a price.".format(days))


def compare(found, models, listed):
    counts, left, used, hour = Counter(), 0, set(), 0
    for record in found:
        if any(amount(record.get(name)) is None for name in COUNTS):
            left += 1
            continue
        used.add(record.get("model"))
        hour += longer(record)
        for name in COUNTS:
            counts[name] += record[name]
    if not sum(counts.values()):
        print("No session here says what it used, so there's nothing to compare.")
        return
    mine = [rates_for(model, models) for model in used]
    rows = [[model, dollars(at(counts, rates, hour)), "used here" if any(rates is one for one in mine) else ""]
            for model, rates in sorted(models.items(), key=lambda item: (at(counts, item[1], hour), item[0]))]
    print("The same {} tokens in, {} read from the cache, {} written to it and {} out, at each model's prices, "
          "checked {}:\n".format(*[tokens(counts[name]) for name in COUNTS] + [listed["checked"]]))
    print("\n".join(table(["model", "cost", ""], rows)))
    print("\nA guide, not a forecast: another model would use a different number of tokens for the same work, and may "
          "need more rounds.")
    if left:
        print("Left out {} line{} that didn't say what was used.".format(left, "" if left == 1 else "s"))


def about_prices(found, listed, models):
    print("{} models, checked {}.".format(len(models), listed["checked"]))
    print("From {}, and kept where {} agrees.".format(listed["source"], listed["compared_with"]))
    lacking = sorted({record["model"] for record in found if record.get("model") and not rates_for(record["model"], models)})
    print("Used here with no price: {}.".format(", ".join(lacking)) if lacking else "Every model used here has a price.")
    if lacking:
        print('Add one in loop.json: "usage": {"prices": {"' + lacking[0] + '": {"input": 1.0, "cache_read": 0.1, '
              '"cache_write": 1.25, "output": 5.0}}}, in dollars for a million tokens.')


def cell(value):
    """A value for a spreadsheet, which would run text that starts like a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in "=+-@\t\r" and value else value


def write_csv(found, models, path, listed):
    head = list(COLUMNS) + ["cost_usd", "cost_kind", "prices_checked"]
    path = Path(path)
    try:
        if path.exists():
            with path.open(encoding="utf-8", newline="") as old:
                if next(csv.reader(old), None) != head:
                    raise Refused("{} is there already and isn't one of these reports, so it was left alone".format(path))
        with path.open("w", encoding="utf-8", newline="") as out:
            lines = csv.writer(out)
            lines.writerow(head)
            for record in found:
                kind, value, _ = cost(record, models)
                lines.writerow([cell(record.get(name)) for name in COLUMNS] + [
                    "" if value is None else "{:.6f}".format(value), kind,
                    listed["checked"] if kind == "estimated" else ""])
    except (OSError, UnicodeDecodeError) as error:
        raise Refused("couldn't write {}: {}".format(path, getattr(error, "strerror", None) or "it isn't a report"))
    print("Wrote {} line{} to {}.".format(len(found), "" if len(found) == 1 else "s", path))


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("what", nargs="?", choices=("prices", "sessions"),
                        help="prices: how old the list is, and what it lacks. sessions: whether your own are counted")
    parser.add_argument("turn", nargs="?", choices=("on", "off"), help="with sessions: count your own, or stop")
    parser.add_argument("--who", choices=("loop", "me"), help="only the loop's sessions, or only your own")
    parser.add_argument("--days", type=int, default=30, help="how far back to look (30)")
    parser.add_argument("--issue", type=int, help="one issue, a line for each session")
    parser.add_argument("--repo", help="one repo, as owner/name")
    parser.add_argument("--by", choices=GROUPS, help="add it up by this, not by agent and model")
    parser.add_argument("--compare", action="store_true", help="the same tokens at each model's prices")
    parser.add_argument("--csv", metavar="FILE", help="write every line behind the report")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if not 1 <= args.days <= 36500:
            raise Refused("--days takes 1 to 36500")
        if args.turn and args.what != "sessions":
            raise Refused("on and off go with sessions: ./factory usage sessions {}".format(args.turn))
        if args.what == "sessions":
            own_sessions(root, args.turn)
            return 0
        listed, models = price_list(root)
        found, skipped = records(root, args.days)
        found = [record for record in found if (args.who is None or (record.get("who") == "me") == (args.who == "me"))
                 and (args.issue is None or record.get("issue") == args.issue)
                 and (args.repo is None or str(record.get("repo")).lower() == args.repo.lower())]
        if args.what == "prices":
            about_prices(found, listed, models)
        elif not found:
            print("No sessions recorded in the last {} days{}.".format(
                args.days, "" if args.issue is None and args.repo is None and args.who is None else " for that"))
            if not files(root):
                print("The loop keeps them from version 2027.02 of the factory on, each time it runs an agent.")
            unread(skipped)
        elif args.csv:
            write_csv(found, models, args.csv, listed)
        elif args.compare:
            compare(found, models, listed)
        else:
            groups = [args.by] if args.by else ["agent", "model"]
            if len({record.get("who") == "me" for record in found}) > 1 and "who" not in groups:
                groups.insert(0, "who")  # apart, and the total adds them up
            say = each(found, models) if args.issue is not None and not args.by else summary(found, models, groups)
            ending(*say, listed, skipped)
        age(listed)
    except Refused as why:
        print("Refused: {}".format(why), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
