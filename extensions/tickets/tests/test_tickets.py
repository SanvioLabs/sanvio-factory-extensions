"""The tickets extension: what steering/tickets.md and skills/create-ticket tell an agent is still how this factory's loop
works. If the loop or the issue template changes, these fail, and the file needs the same change. No agent and no network.
From Sanvio Factory Extensions by Sanvio Labs, MIT: https://github.com/SanvioLabs/sanvio-factory-extensions
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import loop  # noqa: E402 (needs scripts/ on the path first)

TEXT = (ROOT / "steering" / "tickets.md").read_text(encoding="utf-8")


class Template(unittest.TestCase):
    def test_every_section_it_names_is_in_the_issue_template(self):
        template = (ROOT / ".github" / "ISSUE_TEMPLATE" / "loop-task.md").read_text(encoding="utf-8")
        said = TEXT.split("## What each one says")[1].split("\n## ")[0]
        named = re.findall(r"(?m)^- \*\*(.+?):\*\*", said)
        self.assertEqual(len(named), 3)
        for section in named:
            self.assertIn("## " + section + "\n", template)

    def test_every_file_it_links_to_is_here(self):
        links = re.findall(r"\]\((\.\./[^)#]+)", TEXT)
        self.assertTrue(links)
        for link in links:
            self.assertTrue((ROOT / "steering" / link).resolve().is_file(), link)


class Skill(unittest.TestCase):
    """skills/create-ticket: the sections and files it names are still this factory's."""

    HERE = ROOT / "skills" / "create-ticket"
    SKILL = (HERE / "SKILL.md").read_text(encoding="utf-8")

    def test_every_section_it_names_is_in_the_issue_template(self):
        template = (ROOT / ".github" / "ISSUE_TEMPLATE" / "loop-task.md").read_text(encoding="utf-8")
        named = re.findall(r"(?m)^\s*- \*\*(.+?):\*\*", self.SKILL)
        self.assertEqual(len(named), 3)
        for section in named:
            self.assertIn("## " + section + "\n", template)

    def test_every_file_it_links_to_is_here(self):
        links = re.findall(r"\]\((\.\./[^)#]+)", self.SKILL)
        self.assertTrue(links)
        for link in links:
            self.assertTrue((self.HERE / link).resolve().is_file(), link)


class Order(unittest.TestCase):
    """The parent's children, as the loop takes them."""

    READY, BLOCKED = loop.DEFAULTS["ready_label"], loop.DEFAULTS["blocked_label"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.loop = loop.Loop(Path(tmp.name), dict(loop.DEFAULTS))
        self.loop.me, self.loop.log = "me", mock.Mock()
        self.loop.code_host = mock.Mock(open_pr=mock.Mock(return_value=None))

    def taken(self, *children):
        """The number of the child the loop takes for a parent that has these, or None when it waits."""
        self.loop.tracker = mock.Mock(blockers=mock.Mock(return_value=[]), children=mock.Mock(return_value=[
            {"number": number, "title": "A child", "body": "", "state": state, "markers": list(labels),
             "assignees": []} for number, state, labels in children]))
        step = self.loop.epic_step({"number": 1, "title": "The parent", "body": "", "assignees": [],
                                    "markers": [self.READY]})
        return step and step["number"]

    def test_only_the_parent_needs_the_ready_label_and_its_list_is_the_order(self):
        self.assertEqual(self.taken((9, "open", ()), (4, "open", ())), 9)

    def test_the_next_starts_once_the_one_before_is_closed(self):
        self.assertEqual(self.taken((9, "closed", ()), (4, "open", ())), 4)

    def test_a_child_with_the_blocked_label_holds_the_ones_after_it(self):
        self.assertIn("`{}`".format(self.BLOCKED), TEXT)
        self.assertIsNone(self.taken((9, "open", (self.BLOCKED,)), (4, "open", ())))


if __name__ == "__main__":
    unittest.main()
