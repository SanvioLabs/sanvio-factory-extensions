# Moving a factory in or out

The [Open Factory Spec](https://github.com/warpdotdev/open-factory-spec) is a public
file format for a software factory: its workers, skills, stages and the points
where a person decides. This extension writes your factory out in it, so
another tool can read what you've built, and brings in a factory written in it.
Your factory keeps its own layout either way.

In a factory from before 2027.01, type `python3 scripts/open_factory.py` in place of
`./factory open-factory`.

## Write yours out

```bash
./factory open-factory export ../acme-factory
```

The folder has to be new or empty, and outside your factory. You get:

| File | Holds |
|---|---|
| `EXPORT-REPORT.md` | What another tool won't do the same way. Read this first |
| `factory.yaml` | Your repo, your agents, the loop's steps and your `loop.json` settings |
| `workers/` | One each for the foreman, planner, builder and reviewer |
| `stages/` | The loop's three prompts, as it sends them |
| `skills/` | Your skills, unchanged |

It writes only files git tracks, as they are now. If one has changes you haven't
committed, the report says so. It leaves out a `loop.json` that git doesn't track. It never opens `company/` or `projects/`.

In another tool, three things change:

- **The tests.** Here the loop runs them, so an agent can't grade its own work.
  The format has no step like that, so set it up in the other tool's own checks.
- **Your settings.** The number of rounds, the spending limit and the rest have no
  place in the format. They go under `x-sanvio`, which other tools ignore.
- **Your rules.** `AGENTS.md`, `steering/`, your gates and your hooks stay behind.
  The report lists everything that did.

**Before you share it:** the export refuses to run if a skill or `loop.json` holds an
AWS key, a private key or a credential file. It can't spot every password, so read
the commands under `x-sanvio` yourself. Your git remote's address is never
written, since it can hold a token.

## Bring one in

```bash
./factory open-factory import ../their-factory
```

Name the folder that holds its `factory.yaml`. It reads version 0.2.0 of the
format, and the `v1alpha1` that Warp Factories writes.

It makes a branch, `import/<its name>`, from your last commit, and prints the lines
that push it. Your checkout doesn't change. On the branch:

| Theirs | Yours |
|---|---|
| `skills/` | `skills/`. Your own git settings may change line endings, and the report says where. A skill's own `.gitattributes` stays behind, since it can change how git stores and shows your files |
| A worker's own skills | `skills/`. Every session can use them now, not only that worker |
| The tool and model that build and review | `agent` and `reader_agent` in `loop.json`, for Claude Code and Codex, with this skeleton's own limits |
| Settings from an export of yours | `loop.json`, as it was |
| Everything else | A line in `IMPORT-REPORT.md`, with what to do here instead |

If you have a different file in the same place, yours stays and theirs goes beside
it with `.imported` on the end. The loop never reads `loop.json.imported`.

**Before you merge,** read the report, then every skill. A skill is an instruction
to your agents, and someone else wrote these. If `loop.json` came from an
export, the report shows every setting in it, commands word for word: your loop
would use those. Import itself runs nothing it finds, and refuses a link in anything it reads.

What doesn't come across: stage prompts, schedules and other triggers, runners,
scorers, and anything built on a part kept in another repo, such as `extends:
warp/core@^1`. The report names each one.

Reading the format needs [PyYAML](https://pyyaml.org). If it isn't installed and
[`uv`](https://docs.astral.sh/uv) is, import fetches it for that one run and says so.
