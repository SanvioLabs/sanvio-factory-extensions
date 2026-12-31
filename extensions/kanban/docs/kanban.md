# Kanban labels

The `kanban` extension keeps one `kanban:<column>` label on each ticket, so a
board in your tracker, grouped or filtered by label, shows where the loop has it.
It works on GitHub issues, through `gh`.

## The columns

Each ticket gets exactly one. They're checked in this order, and the first that
fits wins:

| Label | When |
|---|---|
| `kanban:done` | Its pull request was merged |
| `kanban:blocked` | It has the loop's blocked label |
| `kanban:review` | Its pull request is open |
| `kanban:building` | The loop is working on it: planning, building or testing |
| `kanban:ready` | It has the loop's ready label |
| `kanban:backlog` | Anything else |

The ready and blocked labels are the ones in your `loop.json`. The loop's own
state comes from `.loop/status.json`. When a person takes the blocked label off,
the ticket goes back to Ready.

## Turn it on

```bash
./factory add kanban
```

Merge the pull request that opens, then label the tickets you have:

```bash
./factory kanban sync
```

To keep the labels right as the loop works:

```bash
./factory hooks on kanban
```

Then stop the loop and start it again. Three hooks run:

- before the loop looks for work, a `sync` of every open ticket, and of the
  loop's tickets whose pull request was merged, which closed them
- when the loop starts a ticket, it moves to Building
- when the loop ends a ticket, it moves to Review if its pull request opened,
  unless it has the blocked label, and to its own column if not

To put one ticket in a column by hand:

```bash
./factory kanban move 42 review
```

The next sync puts it back where the loop has it.

## What it never touches

- It adds and takes off only labels that start with `kanban:`. Your ready
  label, your blocked label and every other label stay as they are. Moving a
  `kanban:` label doesn't start or stop any work.
- It makes a missing `kanban:` label in the repo the first time it needs it,
  and changes no other label's name, colour or description.
- It never comments, closes, assigns or edits a ticket's text.

When `gh` fails, it prints why and exits 0, so the loop carries on. Nothing is
half done that the next sync doesn't put right.

## Take it out

`./factory hooks off kanban`, then `./factory remove kanban`. The `kanban:`
labels stay on your tickets until you delete them in your tracker.
