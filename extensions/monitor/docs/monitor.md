# Watching and running the loop

The `monitor` extension shows what your factory's loop is doing on one page: a
column for each step, and a card for each issue that moves as the loop works. You
can put an issue on the loop, try a blocked one again, and start or stop the loop
from there.

```bash
./factory monitor              # opens the page
./factory monitor --no-open    # prints the address instead
```

It needs a factory on 2027.02 or later. Leave the command running while you look,
and press Ctrl-C to end it. A loop keeps going either way.

## What the columns mean

| Column | What's in it |
|---|---|
| **Waiting** | Issues the loop will take, and any whose run was stopped part way |
| **Planning** | The issue it's writing a plan for |
| **Building** | The issue it's changing code for, with its round |
| **Checking** | The issue whose tests and review are running |
| **Needs you** | A pull request to review, an issue that's blocked, with the loop's reason, or one that's no longer on the loop and hasn't been closed |
| **Done** | Its pull request was merged or closed, or the issue was closed first |

Choose a card to read its plan, test output, review and changes, and the issue as
it is now. A file left by an issue's earlier run says so.

With the `projects` extension on, the page covers every project's loop as well,
and you can pick one repo.

## What you can do there

Each button shows a message first, and nothing changes until you say yes to it.

| Button | What the message says | What a yes does |
|---|---|---|
| **Show it first**, beside an issue's number | The issue's whole text and comments, and its open sub-issues' text | Adds the ready label |
| **Try again**, on a blocked card | Why it stopped, and the same text as it is now | Takes the blocked label off and adds the ready one |
| **Start the loop** | The issue it would take first, or what it would wait for, and that it uses your model account | What `./factory run` does. It keeps going after you close the page |
| **Stop the loop** | The issue it's on | What `./factory stop` does: it ends at its next step |

Read an issue before you say yes. An agent follows its text with nobody watching.
The message points out hidden comments and characters you can't see. If the
issue changes while you read, the page shows it again instead of labelling it. The
loop reads the issue again when it takes it, so an edit made after your yes counts
too: put an issue on the loop only where you trust whoever can edit it.

A label starts nothing by itself. When no loop is running, the page says so.

What a loop you started here prints is in `.loop/monitor-run.txt`, or in
`.loop/projects/<name>/monitor-run.txt` for a project.

## Keep a history

The loop's own files hold only its latest issues. To keep a record of what it
finishes, turn on this extension's two hooks, then stop the loop and start it again:

```bash
./factory hooks on monitor
```

Each issue that ends, and each pull request that's merged or closed, then adds one
line to `.loop/history.jsonl`, every project's included. A line holds the repo, the
issue's number, how it ended, its rounds, tests and review results, minutes and cost,
and its pull request's link. It never holds a title or any text.

The loop notes a merge when it next looks, so one made while it's stopped is added
when it starts again. A pull request it has seen closed isn't watched any more, so one
you reopen and merge later stays down as closed.

**Turn them on early.** The history starts that day, and nothing can fill in what
came before.

Lines are kept 90 days, or as many as `SANVIO_KEEP_DAYS` says, and none are dropped
while `SANVIO_HOLD` is on. A line that can't be read stays. `./factory hooks off monitor` stops it. The file stays
until you delete it.

## Trends

**Trends**, beside **Board**, shows the history of every loop here, together. Pick
14, 30 or 90 days.

| Shows | How it's worked out |
|---|---|
| How long work takes | The middle pull request of those merged or closed in these days: the time the loop worked on it, then the time from opening it to closing it. It isn't shown for fewer than five |
| What finished | Pull requests merged each day, and runs that ended blocked |
| Passed in the first round | Runs whose tests and review both passed in round 1, of all that ended in a pull request or blocked. Skipped tests aren't a pass |
| What it cost | What the loop's agents reported, each day, for every run that ended. The amount for each merge is all of it divided by the merges it paid for, so it includes work that was blocked. A merge whose run ended before these days isn't counted in it, and the page says how many weren't |

An issue you tried again counts once for each run. If some runs reported no cost, the
page says how many, and the real figure is higher. An agent that was cut off part way may not have
reported what it had spent. The page also says how far back the history goes, and how many lines it couldn't read.

Point at a bar for that day's numbers, or open **Each day's numbers** for all of them.

## When the page isn't sure

- **It can't tell if a loop is running.** A loop in a container or on another
  machine has a lock this machine can't check. The page says so, says when that
  loop last wrote anything, and leaves the card at its last step. It has no
  Start button then, since two loops could work the same issue.
- **It couldn't read something.** The last cards stay, and the page says what it
  couldn't read and when it last could.

## What it reads

The page reads the loop's own files in `.loop/`, and the history. While it's open and in view, it
also asks your tracker what's ready and what's blocked, and your code host whether
the pull requests it shows were merged, once a minute at most. It uses your own
sign-in, no agent and no model tokens.

## What it can't do

It can't merge, comment, review or edit, and it can't take an issue off the loop:
remove the ready label for that. Text in an issue or a file can't press a button.

It's served to your own machine only, at an address with a key that changes each
time you start it. Keep that address to yourself: it shows your issues and code,
and can start the loop. It opens your browser through a private file, deleted within
about a minute, so the key isn't on a command line others on the machine could see. It keeps
no record of who looked.
