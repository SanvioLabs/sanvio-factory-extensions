# Check your agent's recommendations

When your agent recommends an option, the `decisions` extension can check it in
two ways. Use either, or both:

- **Your past choices.** It keeps a private record of what you choose, and finds
  the closest ones. This uses no model.
- **Other models.** It puts the question to one or more models you choose. Each
  gives its own pick and why, without being told what your agent recommends.

It never answers for you. A past yes, or a model's pick, is never your yes to
anything now.

It needs a factory on 2027.01 or later.

## Turn on your past choices

```bash
./factory add decisions
./factory decisions on
```

`on` says what's kept and starts only when you type yes. It puts one hook in
`.claude/settings.local.json`, which is this clone's own, so everyone who uses
the factory decides for themselves. Recording starts with your next session.

## Choose other models

First, name each model in `loop.json`. The names are yours:

```json
"decisions": {
  "models": {
    "astra": {"command": "codex exec -m gpt-6.3-astra -s read-only --skip-git-repo-check -"},
    "ergo": {"bedrock": "us.amazon.ergo-1.0", "region": "us-east-1", "profile": "my-aws-profile"},
    "local": {"command": "ollama run my-model", "projects": ["*"]}
  }
}
```

Then choose which are asked:

```bash
./factory decisions use astra         # one
./factory decisions use astra ergo    # both
./factory decisions use               # see what's set up, and what's chosen
./factory decisions use none
```

`use` shows each model's command and projects, and asks for a yes at a terminal,
because each question then costs what that model does. The choice is this clone's
own, so everyone who uses the factory makes theirs. If a model's settings change
in `loop.json` later, it isn't asked again until you choose it again.

| Setting | Means |
|---|---|
| `command` | A command that takes the prompt on stdin and prints its reply. It runs in an empty folder. A path such as `./mine.sh` is from the factory's root |
| `bedrock` | A model ID on Amazon Bedrock, asked through the `aws` command and your own sign-in. `region` and `profile` are optional |
| `projects` | The projects this model may be asked about, by folder name. Left out, it's only the factory itself, `factory`. `"*"` is every project |
| `timeout` | Seconds to wait, 100 unless you say. Many agents stop a command after 120 |

**Check `projects` before you add a customer's.** The question goes to that
model's provider, so name only the projects whose owner has agreed to it. If one
chosen model isn't cleared for a project, none is asked.

The script goes by the project the agent names, and by the folder the command runs
in: run from inside a project, that project has to be cleared too. An agent can
still name the wrong one at the factory's root. So where a customer hasn't agreed to
a model, don't choose that model in the clone you do their work in.

Keep keys out of `loop.json`. Each command uses the sign-in it already has.

## Tell your agent

Put these lines in your factory's `AGENTS.md`:

> Before you recommend an option, check it. Give the question and its options as
> JSON on stdin to `./factory decisions like` and `./factory decisions ask`, with
> the `project` it's about. For `ask`, add what you know as `context`, for and
> against, without saying which you'd pick. Under your recommendation, add a line
> for each that answered: "Past choices: fits, 3 of the 4 closest", "Other models:
> astra agrees, ergo picks B: the tests haven't run". If they point the other way,
> say why you still recommend yours, or change it. Then ask the question in the
> same words, with the same options. When one you asked in ordinary text is answered, record it with
> `./factory decisions add`, only as it was given.

Nothing makes an agent follow them, so treat those lines as a help and not a
check.

## What it does for you

| Command | Does |
|---|---|
| `./factory decisions` | Lists your last ten choices. `--last 50` for more |
| `./factory decisions like "Merge now or wait?" --option "Merge now" --option "Wait"` | The five closest past choices at most, and which option they point to |
| `./factory decisions use astra ergo` | Chooses which models are asked. `use` alone lists them |
| `./factory decisions score` | Says whether past choices, and each model, are any use, on your own record |
| `./factory decisions page` | Opens a page with every choice, how much is stored, and how good each check is |
| `./factory decisions delete 12` | Deletes one choice. `--all` deletes every one, after a yes |
| `./factory decisions off` | Stops recording. The record stays until you delete it |

To correct a choice, delete it.

The page lists your decisions newest first, 25 to a page. Search them by word, project,
kind or dates. Each has up to five dots, one for each similar earlier decision, and a
filled dot means you decided the same way that time. One whose answer isn't an
option this time gets no dot, and nor does one you typed, unless you typed the same words
both times. So a row of filled dots is
something you decide the same way every time.

At the top, bars show how often each second opinion matched what you decided, beside
how often your agent did. They're `score`'s figures. Two histograms show your decisions over
time, and how often you'd decided the same way before. Both follow the search.

The page is one file, `.loop/decisions.html`. It loads nothing, sends nothing and
changes nothing. It's a copy of your record, so it's as private as the record: only
your account can read it, and don't pass it on. Run the command again for newer
choices. It's deleted when you delete a choice, or when an old one is dropped.

## What the agent runs

`like`, `ask` and `add` take JSON on stdin, so quotes in a question can't break the
command:

```bash
./factory decisions like <<'JSON'
{"question": "Merge now or wait?", "options": ["Merge now", "Wait"], "project": "shop"}
JSON

./factory decisions ask <<'JSON'
{"question": "Merge now or wait?", "options": ["Merge now", "Wait"], "project": "shop",
 "context": "Tests pass. One review comment is open."}
JSON

./factory decisions add <<'JSON'
{"question": "Merge now or wait?", "options": ["Merge now", "Wait"],
 "recommended": "Wait", "answer": "Merge now", "project": "shop"}
JSON
```

Each model gives one pick, so `ask` helps least with a question where you can choose
several. `score` leaves those out.

`ask --with ergo` asks only that one of the models you chose, this once. `like` and `ask` refuse to be
told the recommendation, so neither can lean towards it. `add`
is for a question written as ordinary text, which no hook can see, and for other
coding agents. What it writes is the agent's word for what you said, so the list
marks it as recorded by the agent. The rest came through Claude Code's hook. That's
a help when you read the list, and not proof: an agent with a shell could run the
hook itself.

## What's kept

A line for each answer in `.loop/decisions.jsonl`: when, the project, the
question, its options, the one recommended, the one you chose, anything you
typed, and what each model picked if any was asked. Git ignores the file, and
nothing sends it anywhere.

- **The agent sees what it looks up.** Those few past choices go to the model it
  uses, as the rest of the conversation does. The other models never get them.
- **Secrets are taken out by their shape:** cloud and code host keys, tokens,
  private keys, a password in a link, and `password=` with its value. One with no
  known shape stays, so don't type secrets into an answer. The same goes for what
  other models are sent.
- **Lines are kept a year.** To change that, put this in `loop.json`:
  `"decisions": {"keep_days": 90}`. What's past it goes for good the next time the
  record is read or added to, for everyone who takes that change, so look twice at a
  pull request that lowers it.
- **On Windows** the file has its folder's permissions. On macOS and Linux only
  your account can read it.
- **One person to a clone.** If two people share one, their choices mix.

### Keeping projects apart

`like` shows only the current project's choices. The hook knows the project only
from the folder the agent is in when it asks, usually the factory's root. So `like`
and `ask` note the project the agent named, and your answer in that session to the
same question, with the same options, is filed under it. An answer to a question the
agent didn't check first is filed under the factory, whichever project it was about.
A session started inside `projects/` doesn't have the hook, and records nothing. **If
your projects belong to different customers, leave this off.** One customer's question could be
shown while you work on another's.

## Whether it's any use

`score` compares each way of checking with a plain rule, always taking your
agent's recommendation:

- **Past choices.** It goes through your record in order and looks up only what
  came before each choice.
- **Each model.** It counts how often you chose what the model picked, for the
  questions it was asked while recording was on.

Answers you only typed aren't counted, since nobody can say whether "yes, but run the
tests first" went with the recommendation.

It also says how often each disagreed with the recommendation, and how often it
was right when it did. It gives no result from fewer than 20 comparisons. If you
nearly always take the recommendation, expect little from past choices, and
`score` will say so.

The lookup matches words, not meaning. It misses a question asked in other words, and it
works best in languages that put spaces between words.

## Take it out

```bash
./factory decisions off
./factory decisions delete --all
./factory remove decisions
```

Run `off` first. Otherwise Claude Code keeps calling a script that's gone.
