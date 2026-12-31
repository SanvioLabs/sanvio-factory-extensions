# Build with another coding agent, or a model on your own machine

The loop builds with Claude Code, and one line in `loop.json` changes that to any
command that reads a prompt. The `agents` extension gives you that line for
OpenCode, GitHub Copilot CLI, Goose and Kiro, with each one held to the issue's
checkout. It also lets a model on your own machine do the planning and reviewing,
so a factory can run with no code leaving it.

It needs a factory on 2027.01.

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
| `kiro <model>` | Kiro, on a model `kiro-cli chat --list-models` names |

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
| `kiro <model>` | AWS, on your Kiro plan |

Check that company's terms before your code goes there. Goose also fetches a
public list of models when it starts. It sends nothing of yours with that.

## What a build may do

It reads and writes in the issue's checkout and nowhere else. It can't open
`.git`, or a file that holds credentials by its name, such as `.env`. It can't
write where these tools and Claude Code keep their own settings. It has no web and no
plugins. Its shell runs `mkdir` and `git rm`, and in Goose, which has no other way
to read a file, plain `cat`, `head`, `tail`, `sed -n`, `grep`, `wc`, `nl` and `ls`.

A search inside files is refused where it would open one that holds credentials. The
tool is told to search a folder without one, or one kind of file.

So it can't run your tests. The loop does that after each round, and gives the
builder what failed.

What it was refused is in `.loop/issue-<number>/agent.stderr.txt`.

The `AGENTS.md` at the top of the repo reaches the builder, as text. Copilot and Goose
don't load the repo's other instruction files, since those can pull in any file they
name.

Settings for the tool itself in the repo do nothing. Two tools can't ignore all of
theirs, so they won't start where they'd matter:

| Tool | Won't start in a repo with |
|---|---|
| Goose | `.agents/plugins` or `.config/goose` |
| Kiro | `.kiro/settings/mcp.json`, or a file in `.kiro/steering` that brings in one the build may not open |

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

Then on GitHub, with much the same ticket in a private repo of ours, and the local model
still planning and reviewing. The first three ran side by side, so their times are longer:

| Tool | Version | Model | What happened |
|---|---|---|---|
| Kiro | 3.8.2 | `claude-sonnet-5.5` | A pull request in 91 seconds, on the first round |
| OpenCode | 2.5.1 | Amazon Ergo 1.0 on Bedrock | A pull request in 249 seconds, on the second round, for 8 cents |
| Goose | 1.63.0 | `qwen3.6:35b-coding` on the same Mac | A pull request in 280 seconds, on the first round |
| Copilot CLI | 1.0.125 | `qwen3.6:35b-coding` on the same Mac | A pull request in 54 seconds, on the first round |

On 2026-12-30, two newer versions, on much the same ticket in that repo, with
`qwen3.6:35b-coding` doing everything. They ran side by side:

| Tool | Version | What happened |
|---|---|---|
| Goose | 1.64.0 | A pull request in 157 seconds, on the first round |
| Copilot CLI | 1.0.129 | A pull request in 201 seconds, on the first round. It also added a small README nobody asked for |

We checked every price up to 3,000 cents at every whole percentage, and each change was
right.

**The local model was a poor reviewer.** In the first set it passed two changes that were a cent
out for some prices, and tests that never ran. So where your code may leave the
machine, build on a local model and keep Claude Code or Codex as `reader_agent`.
Where it can't, read those pull requests closely.

That's a run or two of a small ticket, so it says these work here, not which is best.
**Not tried yet:** Copilot on a model GitHub hosts, OpenCode with Anthropic or OpenAI,
and Linux or Windows with the real tools.

## What it costs

A model on your machine counts as $0. OpenCode says what a hosted model cost, and
the loop counts it. Copilot says how many tokens it used and not what they cost: with the
`usage` extension and `"cost": "usage"` in `loop.json`, `max_issue_cost_usd` counts an
estimate, if the model has a price: `./factory usage prices` says which of yours don't.
Kiro says neither, so the limit can't see it.

`./factory usage` shows each session by its tool and model, with its tokens where the
tool gives them.

## After you update a tool

An update can change how a tool asks before it acts. This starts the real tools
against a server on your machine that asks for things they mustn't do. No model
runs, so it's free, and it takes about fifteen seconds. It can't cover Kiro, which talks
only to its own service:

```bash
SANVIO_AGENTS_LIVE=1 python3 -m unittest tests.test_agents_live -v
```
