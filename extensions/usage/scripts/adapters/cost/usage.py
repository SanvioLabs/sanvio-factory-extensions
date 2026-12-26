"""Lets the loop's budget count a session whose agent gave no dollars (SPEC-018 in the skeleton): "cost": "usage" in
loop.json. The prices are usage.py's own, so the budget and ./factory usage agree."""
import usage
from adapters.cost import Cost


class Cost(Cost):
    def __init__(self, run, cfg):
        super().__init__(run, cfg)
        listed, self.models = usage.price_list()
        self.checked = listed["checked"]

    def estimate(self, record):
        return usage.cost(record, self.models)[1]
