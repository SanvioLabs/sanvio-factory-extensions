"""The usage extension: its prices, and what it says with them. Runs in a factory, as extensions.py places it, or in
this repo. No network. Standard library only, Python 3.9+."""
import json
import re
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICES = ROOT / "scripts" / "usage_prices.json"
sys.path.insert(0, str(ROOT))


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


@unittest.skipUnless((ROOT / "make_prices.py").exists(), "only where the list is made")
class MakePrices(unittest.TestCase):
    def build(self, ours, theirs, model="claude-x-1", mode="chat"):
        import make_prices
        lite = {model: dict({"litellm_provider": "anthropic", "mode": mode}, **ours)}
        return make_prices.build(lite, {"anthropic": {"models": {model: {"cost": theirs}}}})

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
