# Tickets from a spec

Read this when you're asked to "create tickets for this spec", or to split any
large piece of work into tickets for the loop. What makes one ticket ready is
in [`skills/loop-control/`](../skills/loop-control/SKILL.md), and its shape is
[`loop-task.md`](../.github/ISSUE_TEMPLATE/loop-task.md).

## Before you split

The spec is agreed, no question in it still waits on a person, and it's merged
to the branch the loop builds from, or the loop's agents can't read it. If not,
say what's missing and stop.

## How many

**One ticket when a person could review the whole spec as one pull request.
Otherwise one per phase of its task list,** or, where it has none, one per part
that's useful by itself. Say which you chose and why. Never one per requirement,
and never one per task just because it's a task.

**Check that each can merge alone, in order, and leave the repo working.** Phases
are written as a checklist, so they may not. Look at what the tasks change. Join,
split or reorder phases where they need it, and say what you changed.

## What each one says

Each stands on its own, since the agent that builds it sees that ticket and not
the others:

- **What and why:** the outcome, a link to the spec by its path in the repo, and
  the tasks it covers, such as T001 to T003. Name requirements by ID. Don't copy
  their text.
- **Done means:** a test that fails now and passes after, or a command and what it
  prints. If the spec has a task list, add that the pull request ticks those tasks
  in it.
- **Out of scope:** what the later tickets do.

## The parent

More than one ticket gets a parent: an issue with each ticket attached as a
sub-issue on GitHub, an Epic in Jira, an epic or a feature in Azure Boards. It
holds the objective and a link to the spec.

- **Only the parent gets the ready label** (`ready_label` in `loop.json`, `loop-ready`
  by default). The loop works its children one at a time and waits for each to close
  before the next. A child with the label as well could be taken out of turn.
- **The order is the parent's own list,** or the backlog's in Jira and Azure Boards.
  The loop doesn't read "Depends on" lines or "is blocked by" links, so put what's
  needed first at the top.
- **A step only a person can do** is a child with the blocked label (`blocked_label`,
  `loop-blocked` by default). The loop waits there until someone does it and closes
  it. If `loop.json` sets `"stop_on_block": true`, that label stops the whole loop, so
  have the step done before the parent gets its label.
- **Each child has to reach a finished status before the next starts.** On GitHub the
  merge closes it. The loop never changes a status, so on Jira or Azure Boards a
  person does that, or an automation of yours.

## Where they go

The tracker `loop.json` names in `"tracker"`, or GitHub issues when it names none.
For a repo in `projects/`, that's the repo's own GitHub issues. Where several repos
share one Jira or Azure Boards project, the parent carries that repo's own ready
label. If you can't tell which repo or project is meant, ask.

## Two yeses

1. **Show every draft, in order, with where it will go.** Create them on a yes, and
   attach each to the parent in the order they should be built. Then read the parent
   back and check its children are in that order. Without access to the tracker, give
   the person the drafts to paste.
2. **The ready label is a separate yes.** On a parent it starts every child in turn
   with nobody asked again, so first the person has read them all, and each one the
   loop will build passes the checks in `loop-control`. The parent isn't held to those:
   it has no change of its own.
