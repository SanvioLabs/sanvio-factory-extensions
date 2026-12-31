---
name: create-ticket
description: Turn a rough idea into one ticket the loop can build. Reads the repo, drafts the ticket in the issue template's shape, asks for any decision it's missing, and creates it and labels it ready only on two separate yeses. Use when someone says "make a ticket for this", "write this up for the loop", "turn this into an issue", or describes a change they want the loop to make.
license: MIT. From Sanvio Factory extensions by Sanvio Labs, https://github.com/SanvioLabs/sanvio-factory-extensions
---

# One ticket from an idea

The shape of a ticket is
[`loop-task.md`](../../.github/ISSUE_TEMPLATE/loop-task.md), and what makes one
ready for the loop is in [`loop-control`](../loop-control/SKILL.md). This skill
gets a rough idea into that shape. It writes one ticket. A spec with phases is
split by [`steering/tickets.md`](../../steering/tickets.md) instead.

## Steps

1. **Read the repo first.** The code the idea touches, the project's
   `AGENTS.md` or `CLAUDE.md`, and the open issues. If an open issue already
   covers it, or overlaps, say which and ask whether to add to that one instead.
2. **Draft one ticket** with the template's sections:
   - **What and why:** the outcome the person wants and the reason, in their
     words where they gave them, with the files or behaviour it changes.
   - **Done means:** a test that fails now and passes after, or a command and
     what it prints.
   - **Out of scope:** what this ticket leaves alone, so the loop doesn't drift
     into it.

   Then check the draft against the ready checks in `loop-control`, and fix it
   until it passes them.
3. **Ask, never guess.** If the ticket needs a decision nobody has made, such as
   what's in scope, how something should behave, or what counts as done, ask the
   person. One question at a time, the one that matters most first.
4. **Show the whole draft** and where it will go: the tracker `loop.json` names,
   or the repo's own GitHub issues. Create it only on a yes. Without access to
   the tracker, give the person the draft to paste.
5. **The ready label is a second, separate yes.** It starts the loop on the
   ticket with nobody asked again, so ask after the ticket exists, and add the
   label (`ready_label` in `loop.json`, `loop-ready` by default) only then.
6. **If it's really a spec,** with phases or more than a person could review as
   one pull request, say so and follow
   [`steering/tickets.md`](../../steering/tickets.md) instead.
