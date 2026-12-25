# Discovery session

The `discovery` extension helps a team find out what the factory could do for
them. It reads a repo and a few wiki pages, asks ten plain questions, and
writes a report: what fits, what doesn't, what to fix first, and three to five
draft tickets.

## Run one

Ask your agent for a "discovery session". The
[`discovery`](../skills/discovery/SKILL.md) skill takes it from there. There are
two ways to do it, and both end with the same report:

| | On your own | Led |
|---|---|---|
| Who | Someone on the team, with the agent | Someone alongside you, such as your implementation partner |
| How | The agent asks and explains as it goes | The leader asks, the agent takes notes. [`leading.md`](../skills/discovery/leading.md) has a plan for the room |
| Good for | A first look, at your own pace | Agreeing what goes first, with the people who approve it |

Start alone and bring someone in later if you like. Answers are saved as you
give them, and the session picks up where it stopped.

You need a clone of the repo, usually under `projects/`. A wiki is optional: a
connector works, and so do pages you paste.

## What you get

Everything is in `.sanvio/discovery/<name>/`, which git ignores:

| File | Holds |
|---|---|
| `report.md` | The report |
| `ticket-1.md` onwards | Draft tickets, in the shape the loop works from |
| `answers.md` | Your answers, in your words. Edit them freely |
| `facts-S1.md` | What a script counted in the repo: tests, CI, what changes often |
| `sources.json` | What was read, and when |

## Why you can trust it

Every row in the report's tables names where it came from: a line of code, a
page, or something you said. A script checks that each file and line exists and
that each question was really answered, and fails the report otherwise:

```bash
./factory discovery check <name>
```

It can't check that the source supports the claim. A second agent reads for
that, and so should you.

## Your information

- Reading changes nothing in your repo or wiki, and runs nothing in them.
- What the agent reads goes to the AI model you've set up. Check that's allowed
  for the material first. The skill asks, and saves the answer in `answers.md`
  with the date.
- The script counts how many people committed and never names them.
- The notes stay on your machine. Sharing the folder is up to you.

## Commands

The skill runs these for you.

```bash
./factory discovery start acme                # begin, or see where you left off
./factory discovery repo acme projects/app    # read a repo
./factory discovery page acme "Release guide, https://wiki.example/release"
./factory discovery status acme
./factory discovery check acme
```

In a factory from before 2027.01, type `python3 scripts/discovery.py` in place of
`./factory discovery`.

In PowerShell, a link or text holding `&`, `|`, `^`, `%` or a double quote
doesn't get through `./factory` whole. Give it to the script instead:
`py -3 scripts\discovery.py page acme 'https://wiki.example/a?b=1&c=2'`.

With the `pqc` extension on, the session also offers a post-quantum scan of the
same repo.
