# What's new

Newest first.

## 2026-12-21 · projects: separate checkouts, an honest list, and clearer refusals

From an independent review of the extension:

- Each project checks out in a folder of its own even when the factory's
  `loop.json` sets `worktree_dir`: the project's name is added to it. Before,
  two projects could build in each other's checkout.
- `list` asks the lock whether a loop is really running, so one ended by a
  kill or a reboot reads as stopped, and the issue in hand isn't also counted
  as waiting.
- A `test_timeout` of NaN or infinity is refused, and so is a missing factory
  `AGENTS.md` or a rules file that isn't UTF-8, each in one line.

**Do:** `python3 scripts/extensions.py update projects`.

## 2026-12-21 · projects: the loop on each repo under projects/

The first extension in this repo. `scripts/projects.py run <name>` runs the
skeleton's loop on `projects/<name>`, with the factory's `AGENTS.md` first in
every prompt and the project's state in `.loop/projects/<name>/`. A project's
own `loop.json` sets `test_command` and may set only `test_timeout`, `base`
and the two labels. Needs a skeleton whose `scripts/loop.py` takes a state
folder and a preamble (skeleton #20).

**Do:** `python3 scripts/extensions.py add projects --from
https://github.com/SanvioLabs/sanvio-factory-extensions --path projects`, then
follow its setup lines.
