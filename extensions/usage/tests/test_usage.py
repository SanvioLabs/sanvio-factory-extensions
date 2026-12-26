"""The usage extension: its prices, and what it says with them. Runs in a factory, as extensions.py places it, or in
this repo. No network. Standard library only, Python 3.9+."""
import contextlib
import csv
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
PRICES = ROOT / "scripts" / "usage_prices.json"
sys.path.insert(0, str(ROOT / "scripts"))
import usage  # noqa: E402
import usage_make_prices  # noqa: E402

LIST = {"checked": date.today().isoformat(), "source": "a list", "compared_with": "another", "models": {
    "big": {"input": 10.0, "cache_read": 1.0, "cache_write": 12.0, "cache_write_1h": 20.0, "output": 50.0},
    "small": {"input": 1.0, "output": 5.0}}}


class Prices(unittest.TestCase):
    def setUp(self):
        self.list = json.loads(PRICES.read_text(encoding="utf-8"))

    def test_prices_say_when_and_where_they_came_from(self):
        date.fromisoformat(self.list["checked"])
        commit = re.search(r"[0-9a-f]{40}", self.list["source"]).group()
        self.assertIn(commit, self.list["licence"])
        self.assertIn("MIT. Copyright (c) 2023 Berri AI", self.list["licence"])

    def test_prices_are_dollars_for_a_million_tokens(self):
        for model, rates in self.list["models"].items():
            with self.subTest(model=model):
                self.assertLessEqual({"input", "output"}, set(rates))
                self.assertLessEqual(set(rates), {"input", "cache_read", "cache_write", "cache_write_1h", "output"})
                self.assertTrue(all(0.001 <= rate <= 1000 for rate in rates.values()), rates)
                self.assertGreater(rates["output"], rates["input"])
                self.assertLess(rates.get("cache_read", 0), rates["input"])


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.use(LIST)

    def use(self, listed):
        path = self.root / "prices.json"
        path.write_text(json.dumps(listed), encoding="utf-8")
        patch = mock.patch.object(usage, "PRICES", path)
        patch.start()
        self.addCleanup(patch.stop)

    def record(self, project=None, days=0, **more):
        folder = self.root / ".loop" / (("projects/" + project) if project else "")
        folder.mkdir(parents=True, exist_ok=True)
        when = (datetime.now(timezone.utc) - timedelta(days=days, minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        found = dict({"v": 1, "time": when, "who": "loop", "session": None, "repo": "you/shop", "issue": 12, "round": 1,
                      "step": "build", "agent": "codex", "model": "big", "input": 100000, "cache_read": 1000000,
                      "cache_write": 0, "output": 20000, "reported_usd": None, "credits": None, "seconds": 9, "ok": True},
                     **more)
        with (folder / "usage.jsonl").open("a", encoding="utf-8") as lines:
            lines.write(json.dumps(found) + "\n")
        return found

    def say(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(usage.main(list(args), self.root), code, err.getvalue())
        return out.getvalue() + err.getvalue()


NOTHING = {"model": None, "input": None, "cache_read": None, "cache_write": None, "output": None}


class Report(Case):
    def test_report_marks_reported_and_estimated_and_adds_them_apart(self):
        self.record()                                            # 1 + 1 + 0 + 1 = $3.00
        self.record(agent="claude", reported_usd=0.5)
        said = self.say()
        self.assertIn("2 sessions, $0.50 reported, about $3.00 estimated.", said)
        self.assertIn("checked " + LIST["checked"], said)
        self.assertRegex(said, r"codex +big +1 .*about \$3\.00 estimated")
        self.assertRegex(said, r"claude +big +1 .*\$0\.50 reported")

    def test_report_never_counts_unknown_as_nothing(self):
        self.record(model="nobody-knows")
        self.record(**NOTHING)
        said = self.say()
        self.assertIn("Total: 2 sessions, 2 unknown.", said)
        self.assertIn("no price for nobody-knows (1 line)", said)
        self.assertIn("codex didn't say what it used (1 line)", said)
        self.assertNotIn("$0", said)

    def test_report_one_missing_count_is_unknown(self):
        self.assertEqual(usage.cost(self.record(cache_read=None), LIST["models"])[0], "unknown")

    def test_report_a_reported_nothing_is_nothing(self):
        self.record(reported_usd=0)
        self.assertIn("Total: 1 session, $0.00 reported.", self.say())

    def test_report_a_session_with_two_models_is_one_session(self):
        self.record(session="a")
        self.record(session="a", model="small")
        self.record()
        self.assertIn("Total: 2 sessions", self.say())

    def test_report_covers_the_factory_and_its_projects(self):
        self.record(reported_usd=1, repo="you/factory")
        self.record(project="app", reported_usd=2, repo="you/app")
        self.assertIn("Total: 2 sessions, $3.00 reported", self.say())
        said = self.say("--by", "repo")
        self.assertRegex(said, r"you/app +1 .*\$2\.00")
        self.assertIn("Total: 1 session, $2.00 reported", self.say("--repo", "You/App"))

    def test_report_of_one_issue_has_a_line_for_each_session(self):
        self.record(step="plan", round=None)
        self.record(ok=False)
        self.record(issue=13)
        said = self.say("--issue", "12")
        self.assertRegex(said, r"you/shop#12 +- +plan ")
        self.assertRegex(said, r"you/shop#12 +1 +build \(failed\) ")
        self.assertNotIn("#13", said)
        self.assertIn("No sessions recorded in the last 30 days for that", self.say("--issue", "99"))

    def test_report_looks_back_so_many_days(self):
        self.record(days=40, reported_usd=7)
        self.assertIn("No sessions recorded in the last 30 days.", self.say())
        self.assertIn("$7.00", self.say("--days", "60"))
        self.assertIn("Refused", self.say("--days", "0", code=1))

    def test_report_skips_and_counts_lines_it_cant_read(self):
        self.record(reported_usd=1)
        with (self.root / ".loop" / "usage.jsonl").open("a", encoding="utf-8") as lines:
            lines.write('not json\n{"v": 2, "time": "2099-01-01T00:00:00Z"}\n[]\n\n')
        said = self.say()
        self.assertIn("Total: 1 session, $1.00 reported", said)
        self.assertIn("Skipped 3 lines", said)

    def test_report_with_no_records_says_which_version_keeps_them(self):
        self.assertIn("2027.02", self.say())

    def test_report_csv_has_every_line_and_no_formula(self):
        self.record(model="@big")
        self.record(agent="claude", reported_usd=0.5)
        path = self.root / "out.csv"
        self.assertIn("Wrote 2 lines", self.say("--csv", str(path)))
        with path.open(encoding="utf-8", newline="") as lines:
            rows = list(csv.DictReader(lines))
        self.assertEqual([(r["model"], r["cost_usd"], r["cost_kind"]) for r in rows],
                         [("'@big", "", "unknown"), ("big", "0.500000", "reported")])
        self.say("--csv", str(path))  # its own report can be written again
        path.write_text("my,own,sheet\n", encoding="utf-8")
        self.assertIn("left alone", self.say("--csv", str(path), code=1))
        self.assertEqual(path.read_text(encoding="utf-8"), "my,own,sheet\n")


class Odd(Case):
    def test_report_survives_a_record_with_the_wrong_kinds_of_value(self):
        self.record(session=["a"], model={"b": 1}, repo=7, step=None, input=10 ** 400, issue="12", ok="yes")
        with (self.root / ".loop" / "usage.jsonl").open("a", encoding="utf-8") as lines:
            lines.write("[" * 100000 + "\n" + json.dumps({"v": 1, "time": "2999"}) + "\n")
        for args in ([], ["--by", "issue"], ["--issue", "12"], ["--compare"], ["prices"], ["--csv", str(self.root / "a.csv")]):
            with self.subTest(args=args):
                self.say(*args)
        self.assertIn("Skipped 2 lines", self.say())
        self.assertIn("1 to 36500", self.say("--days", "1000000", code=1))

    def test_report_prints_no_name_that_could_forge_a_line(self):
        self.record(model="big\nTotal: 0 sessions, $0.00", step="\x1b[2Jbuild", repo="\ud800")
        said = self.say("--by", "step") + self.say() + self.say("--by", "repo")
        self.assertNotIn("$0.00", said)
        self.assertNotIn("\x1b", said)
        self.say("--csv", str(self.root / "a.csv"))

    def test_report_dates_the_prices_wherever_an_estimate_is(self):
        self.record()
        self.record(reported_usd=1.0)
        self.assertIn("checked " + LIST["checked"], self.say("--compare"))
        path = self.root / "a.csv"
        self.say("--csv", str(path))
        with path.open(encoding="utf-8", newline="") as lines:
            rows = list(csv.DictReader(lines))
        self.assertEqual(sorted((row["cost_kind"], row["prices_checked"]) for row in rows),
                         [("estimated", LIST["checked"]), ("reported", "")])


class Estimates(Case):
    def test_prices_a_mostly_cached_session_the_same_from_both_ways_of_counting(self):
        codex = self.record(agent="codex", input=10, cache_read=3000, cache_write=400, output=200)
        claude = dict(codex, agent="claude", cache_write_1h=0)
        self.assertEqual(usage.cost(codex, LIST["models"]), usage.cost(claude, LIST["models"]))
        self.assertAlmostEqual(usage.cost(codex, LIST["models"])[1], (100 + 3000 + 4800 + 10000) / 1e6)

    def test_prices_claudes_hour_long_cache_at_its_own_rate(self):
        record = self.record(input=0, cache_read=0, cache_write=1000000, output=0)
        for more, want in (({}, 12), ({"cache_write_1h": 250000}, 14), ({"agent": "claude"}, 20),
                           ({"agent": "claude", "cache_write_1h": 0}, 12), ({"cache_write_1h": 9e9}, 20)):
            with self.subTest(more=more):
                self.assertAlmostEqual(usage.cost(dict(record, **more), LIST["models"])[1], want)

    def test_prices_cached_tokens_as_input_where_theres_no_cached_price(self):
        record = self.record(model="small", input=0, cache_read=1000000, cache_write=1000000, output=0)
        self.assertAlmostEqual(usage.cost(record, LIST["models"])[1], 2)

    def test_prices_find_a_model_by_the_names_agents_give_it(self):
        for name in ("big", "big[1m]", "openai/big", "big-20261225", "big-2026-12-25", "anthropic/big-20261225[1m]"):
            self.assertIs(usage.rates_for(name, LIST["models"]), LIST["models"]["big"], name)
        for name in (None, "", "bigger", "big-pro", "someone/big", "us.big"):
            self.assertIsNone(usage.rates_for(name, LIST["models"]), name)

    def test_prices_in_loop_json_come_first_and_a_bad_one_is_refused(self):
        self.record(model="mine", input=1000000, cache_read=0, output=0)
        own = self.root / "loop.json"
        own.write_text('{"usage": {"prices": {"mine": {"input": 7, "output": 9}}}}', encoding="utf-8")
        self.assertIn("about $7.00 estimated", self.say())
        for bad in ('{"usage": {"prices": {"mine": {"input": 7}}}}', '{"usage": {"prices": {"mine": {"input": "7", "output": 1}}}}',
                    '{"usage": {"prices": {"mine": {"input": 7, "output": 1, "per": 1}}}}', '{"usage": []}', "{"):
            own.write_text(bad, encoding="utf-8")
            self.assertIn("Refused", self.say(code=1), bad)

    def test_prices_say_their_age_and_what_they_lack(self):
        self.record(model="nobody-knows")
        said = self.say("prices")
        self.assertIn("2 models, checked", said)
        self.assertIn("no price: nobody-knows", said)
        self.assertNotIn("WARN", said)
        self.use(dict(LIST, checked=(date.today() - timedelta(days=61)).isoformat()))
        self.assertIn("WARN  the price list is 61 days old", self.say())


class Compare(Case):
    def test_compare_prices_the_same_tokens_at_each_model_and_says_its_a_guide(self):
        self.record()
        self.record(**NOTHING)
        said = self.say("--compare")
        self.assertRegex(said, r"big +\$3\.00  used here")
        self.assertRegex(said, r"small +\$1\.20\n")
        self.assertLess(said.index("small"), said.index("big"))
        self.assertIn("A guide, not a forecast", said)
        self.assertIn("Left out 1 line", said)

    def test_compare_with_nothing_known_says_so(self):
        self.record(**NOTHING)
        self.assertIn("nothing to compare", self.say("--compare"))


@unittest.skipUnless((ROOT / "scripts" / "adapters" / "cost" / "__init__.py").exists(), "a factory from 2027.02 on")
class Budget(Case):
    def test_the_loops_budget_uses_these_prices(self):
        import adapters
        with mock.patch.dict(sys.modules):
            cost = adapters.load("cost", "usage", None, {})
        self.assertEqual(cost.checked, usage.price_list(self.root)[0]["checked"])
        self.assertAlmostEqual(cost.estimate(self.record()), 3)
        self.assertEqual(cost.estimate(self.record(reported_usd=0.5)), 0.5)
        self.assertIsNone(cost.estimate(self.record(**NOTHING)))


class MakePrices(unittest.TestCase):
    def build(self, ours, theirs, model="claude-x-1", mode="chat"):
        lite = {model: dict({"litellm_provider": "anthropic", "mode": mode}, **ours)}
        return usage_make_prices.build(lite, {"anthropic": {"models": {model: {"cost": theirs}}}})

    def test_prices_both_lists_give_are_kept(self):
        kept, left = self.build({"input_cost_per_token": 4e-06, "output_cost_per_token": 2e-05,
                                 "cache_creation_input_token_cost_above_1hr": 8e-06}, {"input": 4, "output": 20})
        self.assertEqual((kept, left), ({"claude-x-1": {"input": 4.0, "output": 20.0, "cache_write_1h": 8.0}}, []))

    def test_prices_that_disagree_or_are_missing_are_left_out_and_named(self):
        for ours, theirs, why in (({"input_cost_per_token": 4e-06, "output_cost_per_token": 2e-05}, {"input": 5, "output": 20}, "input 4.0 or 5"),
                                  ({"input_cost_per_token": 4e-06}, {"input": 4, "output": 20}, "no input or output"),
                                  ({"input_cost_per_token": 4e-06, "output_cost_per_token": 2e-05}, None, "no price")):
            with self.subTest(why=why):
                kept, left = self.build(ours, theirs)
                self.assertEqual(kept, {})
                self.assertIn(why, left[0])


if __name__ == "__main__":
    unittest.main()
