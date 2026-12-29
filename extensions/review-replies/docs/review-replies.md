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

Until you `send`, nothing leaves your machine. Or ask your agent to "answer the
review on 34", and it runs these and asks you before it sends.

## What happens in a run

1. It reads the comments nobody has answered: threads on lines, a review's
   summary, and the conversation. Resolved threads and approvals are left alone.
2. An agent makes the changes in the issue's own checkout and drafts a reply to
   each comment. It can decline, with a reason.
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

## Running it unattended

`run --send` prepares and sends without anyone reading it first. To do that
whenever the loop looks for work, turn its hook on, then stop the loop and start
it again:

```bash
./factory hooks on review-replies
```

It shows what will run and asks first. `./factory hooks off review-replies` turns
it off. In a factory from before 2027.02, add the hook to `loop.json` by hand:

```json
{"hooks": [{"at": "pre:discover", "run": "python3 scripts/replies.py run --send", "timeout": 3600}]}
```

Try it by hand for a while before you do. The tests and the second agent still
check every answer, and a person still merges.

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
