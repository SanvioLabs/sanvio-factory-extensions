# Watching and running the loop

The `monitor` extension shows what your factory's loop is doing on one page: a
column for each step, and a card for each issue that moves as the loop works. You
can put an issue on the loop, try a blocked one again, and start or stop the loop
from there.

```bash
./factory monitor              # opens the page
./factory monitor --no-open    # prints the address instead
```

It needs a factory on 2027.01 or later. Leave the command running while you look,
and press Ctrl-C to end it. A loop keeps going either way.

The line at the top says what the loop is on and how many things need you.

**First time here?** Choose **Show me around**. It lights up one part of the page at a
time and explains it, using the issues you have now. It reads each step aloud where
your browser has an English voice kept on your computer, and the words are always on
screen. An online voice is never used, since that would send your issues' titles to
whoever runs it. **Sound off** stops the talking, and Escape ends the tour.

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
| **Stop the loop** | The issue it's on | What `./factory stop` does: it ends at its next step. If it has moved to another issue since, it asks you again |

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

A project with `hooks` of its own in `loop.json` runs those instead, so copy the two
entries into its list as well.

Each issue that ends, and each pull request that's merged or closed, then adds one
line to `.loop/history.jsonl`, every project's included. A line holds the repo, the
issue's number, how it ended, its rounds, tests and review results, minutes and cost,
and its pull request's link. It never holds a title or any text.

The loop notes a merge when it next looks, so one made while it's stopped is added
when it starts again. A pull request it has seen closed isn't watched any more, so one
you reopen and merge later stays down as closed.

**Turn them on early.** The history starts that day, and nothing can fill in what
came before. A later version of this page will show it as charts.

Lines are kept 90 days, or as many as `SANVIO_KEEP_DAYS` says, and none are dropped
while `SANVIO_HOLD` is on. A line that can't be read stays. `./factory hooks off monitor` stops it. The file stays
until you delete it.

## When the page isn't sure

- **It can't tell if a loop is running.** A loop on another machine, or in a container
  on a Mac or Windows, has a lock this machine can't check. The page says so, says
  when that loop last wrote anything, and leaves the card at its last step. It has no
  Start or Stop button then: two loops could work the same issue, and you stop that one
  where you started it. On Linux the page can see a loop in a container while it runs.
- **It can't say where a pull request is.** It links one only on your code host's own
  site, never on another site that something wrote in the loop's files.
- **It couldn't read something.** The last cards stay, and the page says what it
  couldn't read and when it last could.

## What it reads

The page reads the loop's own files in `.loop/`. While it's open and in view, it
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
