# Watching the loop

The `monitor` extension shows what your factory's loop is doing on one page: a
column for each step, and a card for each issue that moves as the loop works.

```bash
./factory monitor              # opens the page
./factory monitor --no-open    # prints the address instead
```

It needs a factory on 2027.02 or later. Leave the command running while you look,
and press Ctrl-C to end it. The loop isn't touched either way.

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

## When the page isn't sure

- **It can't tell if a loop is running.** A loop in a container or on another
  machine has a lock this machine can't check. The page says so, says when that
  loop last wrote anything, and leaves the card at its last step.
- **It couldn't read something.** The last cards stay, and the page says what it
  couldn't read and when it last could.

## What it reads

The page reads the loop's own files in `.loop/`. While it's open and in view, it
also asks your tracker what's ready and what's blocked, and your code host whether
the pull requests it shows were merged, once a minute at most. It uses your own
sign-in, no agent and no model tokens.

## What it can't do

It changes nothing: it can't label, comment, merge, or start or stop the loop. It
gives you the command to type instead.

It's served to your own machine only, at an address with a key that changes each
time you start it. Keep that address to yourself, since it shows your issues and
code. It keeps no record of who looked.
