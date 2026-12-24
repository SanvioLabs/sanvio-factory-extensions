# Leading a discovery session

For the person running the session with a customer in the room. The agent takes
notes and reads; you lead.

## Before

- Ask for one repo and up to five wiki pages on how work gets done. One small
  repo beats a tour of ten.
- Ask who should be there: someone who does the work, and someone who approves
  it. Without the second, Q6 to Q8 come back as guesses.
- Get a yes, in writing, that the AI model you'll use may read that material.
- If they've done part of it alone, read their answers first.
- Run `scripts/discovery.py repo` beforehand, so the first question isn't about
  something you could have looked up.

## In the room: about 90 minutes

| Time | Do | Leave with |
|---|---|---|
| 10 min | Say what will happen, and that a "no, this doesn't fit" is a fine result | Agreement on what may be read |
| 35 min | Q1 to Q5: the work, and how it's checked | Two or three kinds of work worth weighing |
| 15 min | Q6 to Q8: limits, information, who reviews | What's off the table, and how many pull requests a week they can read |
| 5 min | Q9 and Q10 | What "worth it" means to them |
| 10 min | A break, while the agent drafts | A draft that passes the check |
| 15 min | Read it together, worst news first | Corrections, and tickets they recognise |

## What to listen for

- **"We always have to..."** is work that comes back. Ask for the last time it
  happened.
- **"It depends"** means "done" isn't written down yet. Ask what it depends on.
  That may be the first thing to fix.
- **"Only one person can do that"** is a risk to them, and a poor first job. Ask
  what it would take to write it down.
- **Silence on Q5** usually means there are no tests they trust. Better to hear
  it now than after ten pull requests.

## Into the implementation

Before you leave, agree four things and add them to *Next step*:

1. Which tickets go first. Start with one, not five.
2. Who reads that first pull request, and by when.
3. Which item under *What to put in place first* they'll fix, and which you will.
4. When you'll look at the result together.

Keep the session folder with the customer. It's their information.
