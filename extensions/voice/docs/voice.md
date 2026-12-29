# Talking to the factory

The `voice` extension gives your factory a voice. It opens a page on your own
machine that listens, answers out loud, and speaks up when an issue ends.

```bash
./factory voice                                # opens the page
./factory voice --ask "why is issue 12 blocked"   # one answer as text, no page
```

In a factory from before 2027.01, type `python3 scripts/voice.py` in place of
`./factory voice`.

In PowerShell, a link or text holding `&`, `|`, `^`, `%` or a double quote
doesn't get through `./factory` whole. Give it to the script instead:
`py -3 scripts\voice.py --ask 'your text'`.

Use Edge or Chrome, and allow the microphone when the page asks. You talk to
Newton, a cartoon mad scientist drawn by the page itself. Click him or press
Space, then talk. His goggles light up while he's listening. He holds still if
your system asks for reduced motion. In a browser that can't listen, type
instead; he still answers out loud.

## What to say

| Say | What happens |
|---|---|
| "What's happening?" | Whether the loop is running, what it's on, and what's waiting |
| "What's in the queue?" | The issues that were ready when the loop last looked |
| "Why is issue 12 blocked?" | How the loop left that issue |
| "Start the loop" | It says which issue it would take and asks. On your yes, it works that one |
| "Work on issue 12" | The same, for that issue. It still has to be labelled `loop-ready` |
| "Run everything" | On your yes, it keeps taking ready issues until you stop it |
| "Stop the loop" | It ends at its next step. The issue keeps its label, so the next run takes it again |
| Anything else | A read-only agent reads the factory's files and answers in a few sentences |

When a loop might be running in a container or on another machine, whose lock can't
be seen from here, it says it can't tell and won't start another.

A yes counts for a minute. Saying anything else drops the offer.

**Hands-free** keeps the microphone open and acts only on what follows its
name: "Newton, what's happening?" It's off until you turn it on.

## What it can't do

It never labels an issue, comments, edits a file or merges. Only your own
words start or stop the loop, matched by fixed phrases in the script. The agent
that answers open questions can read files and nothing else, and its answer is
only read out, so text in an issue or a log can't make it act.

A loop it starts keeps going after you close the page or the script.

## Where the audio goes

- **Chrome and Edge send your speech to Google or Microsoft** to turn it into
  text. With Hands-free on, that's everything the microphone picks up, not only
  what follows the name. Type instead for anything that mustn't leave your
  machine.
- **Some voices are online too,** so what it says aloud, issue titles included,
  may go to the browser's maker.
- **Open questions go to your agent,** `claude` by default, with the loop's
  status and the last few things said. They cost what any agent session costs,
  and `max_issue_cost_usd` doesn't count them. Commands and status use no agent.
- The script keeps no recording and no transcript.

The page is served on `127.0.0.1`, so no other machine can reach it, and its
address holds a key made at each start. Anyone with that address on your
machine can start the loop, so don't share it.

## Settings

All optional, in `loop.json`:

```json
{"voice": {"name": "Newton", "port": 8765, "agent_timeout": 180}}
```

| Key | Default |
|---|---|
| `name` | `Newton`. What it's called, and what Hands-free listens for. Pick a word speech recognition gets right |
| `agent` | `claude -p --tools Read,Grep,Glob --strict-mcp-config --no-session-persistence`. The prompt arrives on stdin. Keep whatever you use read-only |
| `agent_timeout` | `180` seconds |
| `port` | `8765` |

## Limits

- English only.
- The queue is what the loop saw when it last looked, not a fresh look at GitHub.
- It covers the factory's own loop, not the loops of the `projects` extension.
