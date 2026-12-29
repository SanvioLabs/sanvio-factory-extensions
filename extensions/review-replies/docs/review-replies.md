# Answering reviews

The loop opens a pull request, you comment on it, and then what? With the
`review-replies` extension, the factory answers: it makes the change you asked
for, or says why not, and replies to each comment.

```bash
./factory replies list      # what's waiting
./factory replies run 34    # prepare an answer to pull request 34
./factory replies show 34   # read the change and every reply
./factory replies send 34   # push it and post the replies
```

In a factory from before 2027.01, type `python3 scripts/replies.py` in place of
`./factory replies`.

Until you `send`, nothing leaves your machine, unless you've given it a mode that
sends by itself (*How much it does alone*, below). Or ask your agent to "answer the
review on 34", and it runs these and asks you before it sends.

## What happens in a run

1. It reads the comments nobody has answered: threads on lines, a review's
   summary, and the conversation. Resolved threads and approvals are left alone.
2. An agent makes the changes in the issue's own checkout and drafts a reply to
   each comment. It can decline, with a reason, or say a comment isn't clear and
   ask what was meant.
3. The script runs your `test_command` itself. If you've set none, it says so.
4. A second agent, which never edits, checks that the change does what was asked
   and nothing else, and that every reply is true. It gets the whole change. One
   over 100,000 characters is thrown away without a review, and the log says so.
5. If that fails, the first agent is told why and tries again, up to
   `max_rounds`. If no round passes, the change is thrown away and the log says
   so.

The whole answer is one commit on top of the pull request. It never forces a
push, resolves a thread, approves or merges. You do.

## Whose comments count

Only those by people who can write to the repo. On a public repo anyone can
comment, and a comment is something an agent acts on, so a stranger's is listed
for you and never shown to an agent.

A review bot counts only when you name it in `loop.json`:

```json
{"replies": {"trust": ["your-review-bot"]}}
```

## What people see

Replies are posted from the account `gh` is signed in to, which may be yours.
Each one ends "Written by the factory's agent", so nobody takes it for you.

## How much it does alone

Set it with `./factory mode review-replies <mode>`, from 2027.02. It starts on `ask`:

| Mode | What it does | What you do |
|---|---|---|
| `report` | Lists the comments that wait | Answer them |
| `strict` | Asks you, at a terminal, before an agent starts, before the push and before the replies. A second model has to pass the answer too | Three yeses |
| `ask` | Prepares each answer | `show`, then `send` |
| `warn` | Sends an answer, unless something says you should look | `show` and `send`, for those |
| `auto` | Sends every answer that passes | Nothing |

**`warn` leaves an answer for you when** a round failed its tests or was sent back
by the reviewer, no tests ran on a change, it declined a comment or wasn't sure
what was meant, it changed a guarded file, or there are more comments than one
read holds. `list` and `show` give the reason.

**`auto` and `strict` throw away** an answer that changes a guarded file: secrets,
sign-in code, whatever builds or deploys, and the factory's own settings. They're
told by path, and `"guarded"` in `loop.json` adds yours.

`strict` needs a second reviewer, on another model than `reader_agent`. Name its
command in `loop.json`. The script can see that the two commands differ, not
that the models do:

```json
{"strict_agent": "claude -p --model <another>"}
```

`strict` isolates nothing: the agent still runs as you.

## Running it unattended

To answer comments whenever the loop looks for work, turn its hook on, then stop
the loop and start it again:

```bash
./factory hooks on review-replies
```

It shows what will run and asks first. `./factory hooks off review-replies` turns
it off. The mode still decides how far it goes: on `ask`, answers wait for you,
and on `strict` and `report` it only lists the comments. Start on `ask` or
`warn`. `.loop/replies/loop.log` shows how often `warn` waited and why, which
tells you whether it's ready for `auto`.

In a factory from before 2027.02 there are no modes. Add the hook to `loop.json`
by hand, and `--send` makes it push and reply with nobody reading first, guarded
files included:

```json
{"hooks": [{"at": "pre:discover", "run": "python3 scripts/replies.py run --send", "timeout": 3600}]}
```

That entry goes on doing the same in a newer factory until you set a mode. Then the
mode decides, and on `report`, `strict` and `ask` the script refuses `--send`: take
the entry out and use `./factory hooks on review-replies`.

Run this way, it answers what's new. Comments it gave up on, because no answer
passed, the budget ran out or it hit an error three times, are left until someone
comments or pushes again.
`list` says which. `./factory replies run 34` tries those again at any time.

## Good to know

- Everything the loop uses, it uses: `agent`, `reader_agent`, `test_command`,
  `max_rounds`, `max_issue_cost_usd` (for each run) and `log_level`. Its log is
  `.loop/replies/loop.log`.
- If someone pushes or comments between `run` and `send`, it stops and asks you
  to run it again.
- If you've changed the issue's checkout yourself, it stops rather than touch
  your work.
- GitHub only for now. It reads up to 100 threads, reviews and comments on a
  pull request, and says when there are more.
- For a pull request you opened yourself, use
  [Sanvio Factory](https://github.com/SanvioLabs/sanvio-factory)'s
  `respond-to-review` skill.
