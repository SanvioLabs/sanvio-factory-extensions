# Build with another coding agent, or a model on your own machine

The loop builds with Claude Code, and one line in `loop.json` changes that to any
command that reads a prompt. The `agents` extension gives you that line for
OpenCode, GitHub Copilot CLI and Goose, with each one held to the issue's
checkout. It also lets a model on your own machine do the planning and reviewing,
so a factory can run with no code leaving it.

It needs a factory on 2027.02.

## Set it up

Install the tool and sign in to it yourself. Then ask whether it's ready:

```bash
./factory agents check opencode ollama/qwen3.6:35b-coding
```

That starts no session. It says which version you have, whether it's the one this
was tried on, and prints the line for `loop.json`:

```json
{
  "agent": "{python} scripts/agents.py opencode ollama/qwen3.6:35b-coding",
  "reader_agent": "{python} scripts/agents.py ollama qwen3.6:35b-coding"
}
```

Stop the loop and start it again. `agent` builds. `reader_agent` plans, and
reviews the change afterwards. They don't have to be the same tool.

| In `agent` | Builds with |
|---|---|
| `opencode <provider>/<model>` | OpenCode. The provider is `anthropic`, `openai`, `amazon-bedrock` or `ollama` |
| `copilot <model>` or `copilot ollama/<model>` | Copilot CLI, on a model Copilot offers or one on your machine |
| `goose ollama/<model>` | Goose, on your machine only |

In `reader_agent`, use `ollama <model>`, Claude Code or Codex. The other tools
don't review here.

You always name the model. Left to choose, a tool can pick a free one hosted by
someone you have no agreement with.

## Where your code goes

| You name | Your code goes to |
|---|---|
| `ollama <model>` or `ollama/<model>` | Nowhere. A model that would run on Ollama's servers is refused, whatever it's called |
| `opencode anthropic/`, `openai/` or `amazon-bedrock/` | That company, on the account you signed in with |
| `copilot <model>` | GitHub, and whoever runs the model you name |

Check that company's terms before your code goes there. Goose also fetches a
public list of models when it starts. It sends nothing of yours with that.

## What a build may do

It reads and writes in the issue's checkout and nowhere else. It can't open
`.git`, or a file that holds credentials by its name, such as `.env`. It can't
write where these tools and Claude Code keep their own settings. It has no web and no
plugins. Its shell runs `mkdir` and `git rm`, and in Goose, which has no other way
to read a file, plain `cat`, `head`, `tail`, `sed -n`, `grep`, `wc`, `nl` and `ls`.

So it can't run your tests. The loop does that after each round, and gives the
builder what failed.

What it was refused is in `.loop/issue-<number>/agent.stderr.txt`.

The repo's `AGENTS.md` still reaches the builder. Settings for the tool itself in
the repo don't. Goose has no way to ignore them, so it won't start in a repo with
`.agents/plugins` or `.config/goose`.

**This isn't a sandbox.** The tool asks before each call and goes by the answer. Your
tests still run whatever the build wrote, as you. For more than that, run the loop
[in a container](../README.md#in-a-container).

## Models on your own machine

- **Room.** Ollama can give a model so little context that the ticket doesn't
  fit, and it drops the rest without a word. A build won't start on under 32,768
  tokens: set `OLLAMA_CONTEXT_LENGTH` where Ollama starts. A plan or a review asks
  for the room it needs, and fails if the model hasn't got it.
- **Copilot's prompt** can't be long: 512 KB on a Mac, 127 KB on Linux and 30 KB
  on Windows. Past that it won't start.
- **Use a stronger reviewer if you can.** See below.

## How good is it?

On 2026-12-24 we gave each tool the same small ticket: add a function, its tests in
a new folder, and delete a file. All of it ran on one Mac with
`qwen3.6:35b-coding`, which planned and reviewed too. GitHub was a stand-in.

| Tool | Version | What happened |
|---|---|---|
| OpenCode | 2.5.1 | A pull request in 71 seconds, on the second round |
| Goose | 1.63.0 | A pull request in 50 seconds, on the first |
| Copilot CLI | 1.0.125 | Blocked after three rounds: its tests needed a package that wasn't there. With the repo's rules saying which test library to use, a pull request in 34 seconds |

**The local model was a poor reviewer.** It passed two changes that were a cent
out for some prices, and tests that never ran. So where your code may leave the
machine, build on a local model and keep Claude Code or Codex as `reader_agent`.
Where it can't, read those pull requests closely.

That's one run or two of one ticket, so it says these work here, not which is best.
**Hosted models haven't been tried yet**, and neither has Linux or Windows with the
real tools.

## What it costs

A model on your machine counts as $0. OpenCode says what a hosted model cost, and
the loop counts it. Copilot doesn't say in dollars, so `max_issue_cost_usd` can't
see it.

## After you update a tool

An update can change how a tool asks before it acts. This starts the real tools
against a server on your machine that asks for things they mustn't do. No model
runs, so it's free, and it takes about ten seconds:

```bash
SANVIO_AGENTS_LIVE=1 python3 -m unittest tests.test_agents_live -v
```
