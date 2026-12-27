# Your past choices, beside each recommendation

The `decisions` extension keeps a private record of what you choose when an
agent asks you something. When the agent next recommends an option, it can look
up your closest past choices and say whether its pick fits them.

It uses no model, and it never answers for you. A past yes is never a yes to
anything now.

It needs a factory on 2027.01 or later.

## Turn it on

```bash
./factory add decisions
./factory decisions on
```

`on` says what's kept and starts only when you type yes. It puts one hook in
`.claude/settings.local.json`, which is this clone's own, so everyone who uses
the factory decides for themselves. Recording starts with your next session.

Then put these lines in your factory's `AGENTS.md`, for the agent:

> Before you recommend an option, look up the person's past choices with
> `./factory decisions like`, giving the question and its options as JSON on
> stdin, with `project` when it's about one in `projects/`. Add one line under
> your recommendation: "Past choices: fits, 3 of the 4 closest", "Past choices:
> you usually chose B, 3 of the 4 closest" or "Past choices: none close". If they
> point the other way, say why you still recommend yours, or change it. When a
> question you asked in ordinary text is answered, record it with
> `./factory decisions add`, only as it was given.

Nothing makes an agent follow them, so treat the line as a help and not a check.

## What it does for you

| Command | Does |
|---|---|
| `./factory decisions` | Lists your last ten choices. `--last 50` for more |
| `./factory decisions like "Merge now or wait?" --option "Merge now" --option "Wait"` | The five closest past choices at most, and which option they point to |
| `./factory decisions score` | Says whether the lookup is any use, on your own record |
| `./factory decisions delete 12` | Deletes one choice. `--all` deletes every one, after a yes |
| `./factory decisions off` | Stops recording. The record stays until you delete it |

To correct a choice, delete it.

## What the agent runs

`like` and `add` take JSON on stdin, so quotes in a question can't break the
command:

```bash
./factory decisions like <<'JSON'
{"question": "Merge now or wait?", "options": ["Merge now", "Wait"], "project": "shop"}
JSON

./factory decisions add <<'JSON'
{"question": "Merge now or wait?", "options": ["Merge now", "Wait"],
 "recommended": "Wait", "answer": "Merge now", "project": "shop"}
JSON
```

`like` refuses to be told the recommendation, so it can't lean towards it. `add`
is for a question written as ordinary text, which no hook can see, and for other
coding agents. What it writes is the agent's word for what you said, so the list
marks it as recorded by the agent.

## What's kept

A line for each answer in `.loop/decisions.jsonl`: when, the project, the
question, its options, the one recommended, the one you chose, and anything you
typed. Git ignores the file, and nothing sends it anywhere.

- **The agent sees what it looks up.** Those few past choices go to the model it
  uses, as the rest of the conversation does.
- **Secrets are taken out by their shape:** cloud and code host keys, tokens,
  private keys, a password in a link, and `password=` with its value. One with no
  known shape stays, so don't type secrets into an answer.
- **Lines are kept a year.** To change that, put this in `loop.json`:
  `"decisions": {"keep_days": 90}`. The next answer drops what's past it.
- **On Windows** the file has its folder's permissions. On macOS and Linux only
  your account can read it.
- **One person to a clone.** If two people share one, their choices mix.

### Keeping projects apart

`like` shows only the current project's choices. The hook knows the project only
from the folder a session is in, so a session at the factory's root files its
choices under the factory, whichever project they were about. **If your projects
belong to different customers, leave this off.** One customer's question could be
shown while you work on another's.

## Whether it's any use

Someone who nearly always takes the recommendation will get little from this, and
`score` says so. It goes through your record in order, looks up only what came
before each choice, and compares two rules: go with past choices, or always take
the recommendation. It gives no result from fewer than 20 comparisons.

It matches words, not meaning. It misses a question asked in other words, and it
works best in languages that put spaces between words.

## Take it out

```bash
./factory decisions off
./factory decisions delete --all
./factory remove decisions
```

Run `off` first. Otherwise Claude Code keeps calling a script that's gone.
