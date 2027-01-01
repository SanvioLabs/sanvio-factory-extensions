# Kanban labels

The `kanban` extension keeps one `kanban:<column>` label on each ticket, so a
board in your tracker, grouped or filtered by label, shows where the loop has it.
It works on GitHub issues, through `gh`. A factory or project whose tickets are on
Jira or Azure Boards gets no labels, and a sync says so.

## The columns

Each ticket gets exactly one. They're checked in this order, and the first that
fits wins:

| Label | When |
|---|---|
| `kanban:done` | Its pull request was merged |
| `kanban:blocked` | It has the loop's blocked label |
| `kanban:review` | Its pull request is open |
| `kanban:building` | A loop that's running is working on it: planning, building or testing |
| `kanban:ready` | It has the loop's ready label |
| `kanban:backlog` | Anything else |

The ready and blocked labels are the ones in your `loop.json`. The loop's own
state comes from `.loop/status.json`.

- **Projects.** With the `projects` extension on, each project's tickets go by
  that project's own loop and settings. `./factory kanban sync` covers the
  factory and every project, and the hooks cover the repo their loop works.
- **Back from Blocked.** When the loop blocks a ticket, it takes the ready label
  off too. Unblock it the loop's way: replace the blocked label with the ready
  one, as the monitor's **Try again** does. The next sync moves it to Ready.
  With the blocked label off and no ready label, it's in Backlog, because the
  loop won't take it.
- **A loop that stopped.** A loop that was stopped or killed part way leaves
  its ticket as working in `.loop/status.json`. When no loop is running, that
  ticket goes by its labels instead, so it isn't left in Building.
- **Pull request links.** An agent's code can write to `.loop/status.json`, so a
  pull request link from it is used only when it's a pull request on this
  repo's own host and repo. Any other link is ignored, and that ticket goes by
  its labels.
- **More than 500 open tickets.** A sync looks at the newest 500 open tickets
  and says so when there are more. The older ones keep the `kanban:` label they
  have until you move them with `kanban move`.

## Turn it on

```bash
./factory add kanban
```

Merge the pull request that opens, then label the tickets you have:

```bash
./factory kanban sync
```

To keep the labels right as the loop works, on a factory on 2027.01 or later,
which is the first with `hooks on`:

```bash
./factory hooks on kanban
```

On an older factory, run `./factory kanban sync` when you want the labels put
right. Once the hooks are on, stop the loop and start it again. Three hooks run:

- before the loop looks for work, a `sync` of every open ticket, and of the
  loop's tickets whose pull request was merged, which closed them
- when the loop starts a ticket, it moves to Building
- when the loop ends a ticket, it moves to Review if its pull request opened,
  unless it has the blocked label, and to its own column if not

Each look takes a few GitHub requests, however many tickets have finished.

To put one of the factory's own tickets in a column by hand:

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

When `gh` fails, it prints why and exits 0, so the loop carries on. A ticket
`gh` fails on is named, and a sync still puts the rest right. Nothing is half
done that the next sync doesn't put right.

## Take it out

`./factory hooks off kanban`, then `./factory remove kanban`. The `kanban:`
labels stay on your tickets until you delete them in your tracker.
