# Your factory in the open format

The [Open Factory Spec](https://github.com/warpdotdev/open-factory-spec) is a public
file format for a software factory: its workers, skills, stages and the points
where a person decides. This extension writes your factory out in it, so
another tool can read what you've built. Your factory keeps its own layout, and
nothing in it changes.

## Write it out

```bash
./factory open-factory export ../acme-factory
```

The folder has to be new or empty, and outside your factory. In a factory from
before 2027.01, run `python3 scripts/open_factory.py export ../acme-factory`.

You get:

| File | Holds |
|---|---|
| `EXPORT-REPORT.md` | What another tool won't do the same way. Read this first |
| `factory.yaml` | Your repo, your agents, the loop's steps and your `loop.json` settings |
| `workers/` | One each for the foreman, planner, builder and reviewer |
| `stages/` | The loop's three prompts, as it sends them |
| `skills/` | Your skills, unchanged |

It writes only what git tracks. If your `loop.json` isn't committed, the report
says so and the export leaves it out. It never opens `company/` or `projects/`.

## What changes in another tool

- **The tests.** Here the loop runs them, so an agent can't grade its own work.
  The format has no step like that, so set it up in the other tool's own checks.
- **Your settings.** The number of rounds, the spending limit and the rest have no
  place in the format. They go under `x-sanvio`, which other tools ignore.
- **Your rules.** `AGENTS.md`, `steering/`, your gates and your hooks stay behind.
  The report lists everything that did.

## Before you share it

The export refuses to run if a skill or `loop.json` holds an AWS key, a private key or a
credential file. It can't spot every password, so read the commands under
`x-sanvio` yourself. Your git remote's address is never written, since it can hold a token.

It writes version 0.2.0 of the format, as published on 2026-12-18.
