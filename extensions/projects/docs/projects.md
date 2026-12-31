# Projects on the loop

The `projects` extension lets your factory's loop work issues in your other
code repos. Clone a repo into the factory's `projects/` folder
([`projects/README.md`](https://github.com/SanvioLabs/sanvio-factory-skeleton/blob/main/projects/README.md) in the skeleton) and the loop works
that repo's GitHub issues and opens its pull requests there. The skeleton's
loop opens pull requests and never merges them; that holds here too.

```bash
./factory projects run app        # projects/app's ready issues, until none are left
./factory projects run app --once # one issue, then stop
./factory projects stop app       # that project's loop ends at its next step
./factory projects list           # each project: running or stopped, its issue, how many wait
```

`list` says it can't tell when a project's loop runs in a container or on another
machine, whose lock can't be seen from here.

In a factory from before 2027.01, type `python3 scripts/projects.py` in place of
`./factory projects`.

Each project is a loop of its own, so run one per project, in its own
terminal or service. They run beside the factory's own `./factory run`
and share nothing: each has its own lock, log and status.

## Put a project on the loop

1. Clone its repo into `projects/<name>`. Its `origin` has to be on github.com.
2. Add `projects/<name>/loop.json` with at least `test_command`:

   ```json
   {"test_command": "npm test", "base": "main"}
   ```

   `""` skips the tests: a round then passes on the reviewer alone, and the
   pull request says the change is untested.
3. Create the two labels in that project's repo, from inside its folder:

   ```bash
   cd projects/<name> && gh label create loop-ready && gh label create loop-blocked
   ```

4. Label an issue there `loop-ready`, then `./factory projects run <name>`
   from the factory's root.

## What a project's `loop.json` may set

Only `test_command` (required), `test_timeout`, `base`, `ready_label` and
`blocked_label`. Anything else is refused, so a project can't choose the
agent the loop runs, what it may spend, how many rounds it takes or where its
checkouts go.

Everything else comes from the factory's own `loop.json`, and can be set for
one project in a `"projects"` block there. Setting a cost budget is a good
idea; the skeleton's default is none:

```json
{"max_issue_cost_usd": 3, "projects": {"app": {"max_rounds": 5, "max_issue_cost_usd": 4}}}
```

The order is: the loop's defaults, the factory's `loop.json`, its `"projects"`
entry for that folder, then the project's own keys, which win. The factory's
own `test_command`, `base` and labels describe the factory, so a project never
inherits them.

## Several repos on one Jira or Azure Boards project

On GitHub each repo has its own issues. On another tracker, one project often
holds the tickets for many repos, and the ready label is what says which repo a
ticket is for. Give each project a label of its own in its `loop.json`:

```json
{"test_command": "npm test", "ready_label": "loop-ready-app"}
```

Then label a ticket `loop-ready-app` to have it built in `projects/app`. `run`
refuses a project whose label the factory's own loop or another project also
watches, because both would build the ticket. A ticket is built in one repo: for
work that spans two, write a ticket for each.

## What a project's repo still controls

Put only repos you trust on the loop, because whoever can merge to one
controls three things the loop runs on your machine, as the user running it:

- **Its `test_command`.** It's a shell command from that repo, run after
  every build. Treat it as that repo's code. The factory's `"projects"`
  block can't override it, since the project's own value always wins.
- **Its agent settings.** The agents run inside the project's checkout, so
  files there that your agent reads, such as `.claude/settings.json`, apply
  to them.
- **Its rules.** Every prompt says the project's own `AGENTS.md` or
  `CLAUDE.md` adds to the factory's rules and never loosens them, but that's
  an instruction to the agent, not something the loop can enforce. A rules
  file that is a symlink is refused.

The skeleton's README, [*Where to run it*](https://github.com/SanvioLabs/sanvio-factory-skeleton#the-loop), says how to
keep the loop contained: a container, a VM or a user of its own, and a
token scoped to the repos it works.

## Whose rules the agents follow

Every prompt starts with the factory's `AGENTS.md`, then says the project's
own rules add to it and never loosen it, then gives the project's own
`AGENTS.md`, or its `CLAUDE.md` if it has none.

## Where things go

| What | Where |
|---|---|
| The project's loop state: `status.json`, `loop.log`, `lessons.md`, `issue-N/`, its lock | `.loop/projects/<name>/` in the factory, which git ignores |
| Its build checkouts | `~/.sanvio-loop/<factory>/<name>/`, unless `worktree_dir` says otherwise |
| In the project's repo | Only the loop's `loop/issue-N` branches and its pull requests |

The design is SPEC-004 in the skeleton,
[`docs/specs/004-projects/SPEC.md`](https://github.com/SanvioLabs/sanvio-factory-skeleton/blob/main/docs/specs/004-projects/SPEC.md).
