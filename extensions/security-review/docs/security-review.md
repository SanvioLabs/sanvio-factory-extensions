# A security review before each pull request opens

The loop's reviewer asks whether a change does what the plan says. It doesn't
ask whether someone could abuse it. The `security-review` extension adds a second
reviewer that does: it reads the change as an attacker would, and has to show the
attack for anything it calls serious.

## In the loop

```bash
./factory hooks on security-review     # shows what will run and asks. Needs a factory on 2027.02
```

Then stop the loop and start it again. From then on, once a round's tests and
review pass:

| The reviewer says | What happens |
|---|---|
| `READY` | The pull request opens |
| `NOT-READY` | Its Critical and High findings go to the builder, who gets another round. After `max_rounds` the issue blocks |
| Nothing clear, or it failed or ran out of time | The issue blocks: nobody checked it |

Medium and Low findings don't stop anything. They're in the report. If the change
goes round again, the reviewer is told what it found last time and has to say
whether it's fixed.

It skips a change that only touches `.md` files, unless they're instructions an
agent follows, such as `AGENTS.md` or a skill.

## By hand

```bash
./factory security review projects/app              # what its branch changes
./factory security review projects/app --all        # the whole repo
```

In a factory from before 2027.01, type `python3 scripts/security.py` in place of
`./factory security`. It reads what's committed, prints the findings' titles, and
keeps the report under `.sanvio/security/`. It exits 0 for READY, 3 for NOT-READY
and 1 when it couldn't tell.

## What it costs

One agent session for each round that passes its tests and review, so usually one
or two an issue. **`max_issue_cost_usd` doesn't count it.** What each one cost is
in `security.jsonl`, in the issue's folder.

On the small changes we tried it on, with Claude Code's default model, a review
came to about 30 to 35 cents. A bigger change costs more.

It uses the loop's `reader_agent`. To use another model, name it in `loop.json`:

```json
{"security_agent": "claude -p --model <name>"}
```

## Where the findings are

In `.loop/issue-<number>/` on the machine that runs the loop: `security.md` is the
last report. Nothing it says goes in the pull request, a comment or the loop's
log, since on a public repo that would show people the hole.

## Does it work?

Twelve small changes come with it, ten with something wrong and two without. With
the `evals` extension on:

```bash
./factory evals security      # says how many sessions it will start, and waits for a yes
```

On 2026-12-24 Claude Code's default model got all twelve right, once each, for
$3.53. That's a small set, and one run of it: run it yourself after you change
the model or the instructions.

## What it can and can't do

- **It can miss things.** READY means one careful reader found no way in. It
  isn't proof, and it doesn't replace a person's review.
- **It reads, and runs nothing.** It doesn't test a running system. It doesn't run
  a dependency or secret scanner either: the `findings` extension works through
  those tools' reports.
- **A change can't brief its own reviewer.** Its instructions come from your
  factory, not from the repo it's reading. It works in a copy where `AGENTS.md`,
  `CLAUDE.md` and `.claude/` are as they were before the change. The ticket and
  the code are handed over as data. That makes it harder to talk round, not
  impossible.
- **The agent has the access you gave it.** It's told not to edit or run
  anything, and its copy is thrown away, but what it's allowed to do comes from
  the command in `loop.json`. Keep that one to reading.
