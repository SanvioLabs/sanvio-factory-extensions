# What's new

Newest first.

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
