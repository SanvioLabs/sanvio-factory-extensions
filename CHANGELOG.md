# What's new

Newest first.

## 2027-01-01 · A pull request tests what it changes

CI tested every extension on each push to a pull request. It now tests the ones
the pull request changes and those that depend on them, and still checks every
folder. A change to the tests' own tools or the skeleton's commit tests them all,
and so does each merge to `staging` and each release. A new push ends the run it
replaces.

**Do:** if your extension's tests use another extension without requiring it, add
the pair to `USES` in `tests/in_skeleton.py`.

## 2026-12-31 · security-review: links can't lead the reviewer astray

A change could turn `.claude/` into a link, and the reviewer then read the
change's own settings, or a file outside its copy was deleted. Links are now put
back as they were before the change, nothing is deleted through one, and a file
your own links lead to, such as `.claude/skills` to `tools/skills`, goes back
too. This was never in a release.

**Do:** if you took this extension from `staging`, `./factory update security-review`.

## 2026-12-31 · Each release carries one file per extension

From 2027.01, each release on GitHub carries a `<name>.json` for every
extension: its name, this repo, its folder and the commit the release was made
from. `.github/release.py files` writes them. GitHub counts each file's
downloads, and the count is public; nothing is sent to Sanvio Labs.

**Do:** nothing.

## 2026-12-31 · reviews.json: which extensions a person has reviewed

`reviews.json` has an entry for each extension, plus `workflows`. It gives
each one's title, summary, author, category and repo, and for one a person has
reviewed, the commit, who reviewed it and when. `python3 tests/reviews.py record`
records a review, and refuses while the folder has uncommitted changes. `list`
prints the reviews that still hold, leaving out any whose folder has changed
since. `check`, which CI runs, fails when an extension has no entry or an entry
is missing a field. A new extension's author and category can wait, left empty:
`check` names them without failing, and `record` refuses that entry until
they're set. For `workflows`, which
lives in another repo, `record` takes the reviewed commit with `--commit`. None
is reviewed yet. The README's *Reviewed* section says what a review covers.

**Do:** nothing.

## 2026-12-31 · kanban: a label for each ticket's column

A new extension. It keeps one `kanban:` label on each GitHub ticket, for the
column the loop has it in: Backlog, Ready, Building, Blocked, Review or Done.
A board in your tracker that groups by label then shows the loop's work. The
column comes from the loop's own state, the ready and blocked labels, and the
ticket's pull request. It adds and takes off only `kanban:` labels, and a `gh`
failure never stops the loop: the next sync puts the label right. With the
`projects` extension on, each project goes by its own loop. `docs/kanban.md` has
the columns.

**Do:** run `./factory add kanban`, merge its pull request, and run `./factory kanban sync`. On a factory on 2027.01 or later, run `./factory hooks on kanban` and start the loop again, so the labels stay right as it works.

## 2026-12-31 · tickets: one ready ticket from a rough idea

Tell your agent an idea and ask for a ticket. The `tickets` extension's new
`create-ticket` skill reads the repo and its open issues, drafts one ticket in
the issue template's sections, and asks you for any decision it can't make. It
creates the issue only on a yes, and adds the ready label only on a second,
separate yes. A spec with phases still goes through `steering/tickets.md`.

**Do:** run `./factory update tickets` (`python3 scripts/extensions.py update tickets` in a factory from before 2027.01).

## 2026-12-31 · monitor: a line that sums it up, and a tour

The page now opens with one line: what the loop is on, by name, and how many things need
you. **Show me around** walks through the page a part at a time, using the issues you have
now, and reads each step aloud. It speaks only with a voice kept on your computer, so no
issue title is sent anywhere, and the words are always on screen. Someone who had never
seen the page took a few minutes to read it, and didn't know where to start.

**Do:** run `./factory update monitor`.

## 2026-12-31 · pqc: check a server's TLS, and notes for each move

`./factory pqc tls example.com` asks a running server what key exchange it
agrees. It prints `PASS` and exits 0 when the server agrees an ML-KEM group by
default, and `FAIL` with the group it got, exit 1, when it doesn't. A `WARN`
says the server refused classical `X25519` on its own, which locks out older
clients. It needs OpenSSL 3.5 or later (`$OPENSSL`, the one on `PATH`, or
Homebrew's `openssl@3`), and it's the only `pqc` command that opens a
connection, only to the host you type.

The `pqc-review` skill has four reference notes, for moves in application
code, at servers and load balancers, in tokens and signatures, and on what not
to change. Each ticket it drafts names the note it follows. It now ranks
256-bit curves that protect long-lived data above P-384, under NSA's advisory
PP-26-4956. The scan's priorities are unchanged. The notes and the TLS check
are adapted from DrCintas/quantum-safe (MIT): `docs/pqc.md` has the credits.

**Do:** run `./factory update pqc` (`python3 scripts/extensions.py update pqc` in a factory from before 2027.01).

## 2026-12-30 · pqc: dependencies and SSH key exchange

`pqc scan` now reads `requirements.txt`, `pyproject.toml`, `package.json`,
`Cargo.toml` and `go.mod`, and flags a fixed list of packages: `pycrypto`,
`node-rsa`, `x25519-dalek`, `crystals-kyber` and `kyber-py`, and a Go version
before 1.24. It flags an SSH `KexAlgorithms` line with no post-quantum method.
It no longer flags TLS 1.0 or 1.1 that a config turns off, as in Apache's
`SSLProtocol all -TLSv1 -TLSv1.1`. Lock files are still left out.

## 2026-12-30 · tickets: a spec becomes tickets

A new extension. Ask your agent to "create tickets for this spec". It drafts one
ticket when a person could review the whole spec as one pull request. Otherwise it
drafts one per phase, under a parent that the loop works in order. It shows you every
draft and where it will go before it creates any, and the ready label is a second yes.
It's guidance your agent follows, with no script. It works for GitHub, Jira and Azure
Boards.

**Do:** `./factory add tickets --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/tickets`.

## 2026-12-29 · jira: Jira Cloud for the loop

Your factory's loop can take its work from a Jira Cloud project and open its pull
requests on GitHub. The label `loop-ready` queues a ticket. An epic is worked child
by child in backlog order, and the fields you name go into the ticket. The loop
changes its own two labels and comments, and never moves a ticket to another status.
You pipe the Jira API token to it as it starts. It refuses one in its environment,
where other programs running as you could read it.

It needs a factory on 2027.01 or later, and refuses to run on an older one, whose
pull requests would close GitHub's own issue of the same number. It has worked one
small ticket on a live Jira site. Epics haven't been tried on one: `docs/jira.md`
says what to watch.

One Jira project can hold the tickets for several repos: with the `projects`
extension, give each repo a `ready_label` of its own. `projects` now refuses to run
a repo whose label another of the factory's loops watches, since both would build
the ticket. That holds for Azure Boards too, and changes nothing on GitHub issues.

**Do:** to turn it on, run `./factory add jira --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/jira`,
then the setup lines it lists. If you use `projects` too, run `./factory update projects`.

## 2026-12-29 · usage: what your agents used, and about what it cost

A new extension. `./factory usage` adds up the tokens and dollars of the loop's
sessions by agent, model, repo, step, day or issue. Where an agent gives no
dollars, as Codex doesn't, it estimates them from a price list and says so. A
session it can't price is counted as unknown, never as $0. `--compare` shows the
same tokens at other models' prices. `./factory usage sessions on` counts your own
Claude Code and Codex sessions in this factory too, from then on.

**Do:** needs version 2027.01 of the factory, which keeps the records. Then
`./factory add usage` and `./factory usage`.

## 2026-12-29 · monitor: see what the loop is doing, and run it, on a page

A new extension. `./factory monitor` opens a page on your own machine with a column
for each step of the loop, and a card for each issue. One column, *Needs you*, holds
the pull requests to review and the issues that stopped, with why. Choose a card for
its plan, tests, review and changes. It covers every project when `projects` is on.

From the page you can also put an issue on the loop, try a blocked one again, and
start or stop the loop. Each shows a message first and does nothing until you say
yes. An issue's whole text is shown before it's labelled, and if it changes while
you read, it's shown again. It works where the loop is signed in as a GitHub App too.

It can also keep a history of what the loop finishes, for charts in a later release:
one line for each issue and each pull request, with no titles or text. That's off
until you turn it on.

`azure-devops` can now read one work item with its comments, which those buttons need.

**Do:** it needs a factory on 2027.01. Then `./factory add monitor`, and
`./factory monitor`. To start the history, run `./factory hooks on monitor`, then stop
the loop and start it again. It can't be filled in later. On Azure DevOps, run `./factory update azure-devops` too.

## 2026-12-29 · agents: build with OpenCode, Goose, Copilot CLI or Kiro

A new extension. One line in `loop.json` has the loop build with another coding
agent, or with a model on your own machine, and plan and review with one too.
`./factory agents check <tool> <model>` prints the line. Each tool is held to the
issue's checkout, and nothing is said to work that hasn't built an issue here.
With the `usage` extension on, each session shows its tool, its model and its tokens.
Kiro doesn't say how many it used, so its sessions count as unknown.

**Do:** nothing. It needs a factory on 2027.01.

## 2026-12-29 · aws-code-review: AWS's review agents on your rules

A new extension, for teams that use the AWS Security Agent or the AWS DevOps Agent.
It writes the files those agents read from one set of rules, can check in CI that they
still match, and keeps the findings your team has accepted, each with a reason and a
date to look again. None of that calls AWS.

If you turn its hook on, the Security Agent also scans each change before its pull
request opens, and serious findings go back to the builder. That uploads your code to
your own AWS account, and AWS may charge for it. It needs a factory on 2027.01, and
hasn't run against a real account yet.

**Do:** nothing. To try it: `./factory add security-review`, merge that, then
`./factory add aws-code-review`.

## 2026-12-29 · aws-well-architected-review: how sound is your system on AWS?

A new extension. Ask your agent for a "Well-Architected review" and it goes through
AWS's 50 questions with you: it reads the infrastructure code, asks what code can't
show, and writes a report where every answer has a source and every unknown is
listed. It ends in up to five draft tickets. It needs no AWS account. If your
support plan includes AWS's own automated review, it can add that too. That part
hasn't run against a real account yet.

**Do:** nothing. To try it: `./factory add aws-well-architected-review`.

## 2026-12-29 · security-review: read each change as an attacker would

A new extension. Once a change passes its tests and the loop's own review, a
second reviewer looks for ways to abuse it. A serious finding, with the attack
written out, goes back to the builder before the pull request opens. In the loop
it needs a factory on 2027.01. By hand, `./factory security review projects/<name>`
works in any. It adds an agent session to each round that passes, and
`max_issue_cost_usd` doesn't count what that costs.

`evals` can now test it: `./factory evals security`, on twelve cases.

**Do:** nothing. To try it: `./factory add security-review`.

## 2026-12-29 · review-replies: choose how much it does without you

Five modes, set with `./factory mode review-replies <mode>` in a factory on
2027.01. `ask`, the default, prepares and waits. `warn` sends the plain ones and
leaves you the rest, with the reason. `auto` sends everything that passes,
`report` only lists, and `strict` wants your yes at each step and a second model's
review. It can now also ask a reviewer what they meant. A hook you added by hand
does what it did until you set a mode.

**Do:** nothing. To use modes: `./factory update review-replies`.

## 2026-12-29 · Two hooks you can turn on with one command

`review-replies` and `findings` each offer their hook, so you no longer copy it
into `loop.json`: `./factory hooks on findings` shows what will run and asks
first. It needs a factory on 2027.01. An older one works as before, and each
guide still has the entry to add by hand.

**Do:** nothing, if you added the hook by hand. To let the command look after it,
take yours out of `loop.json` first.

## 2026-12-29 · open-factory: your factory in the open format, and back

A new extension, for the Open Factory Spec's format, 0.2.0.
`./factory open-factory export <folder>` writes your factory out in it: workers,
stages, skills and settings. `./factory open-factory import <folder>` brings in a
factory written in it, or one from Warp Factories, on a branch of its own: the
skills, and which agent and model build and review. Each writes a report of
what another tool won't do the same way, or what didn't carry. Neither
changes your checkout or pushes.

**Do:** `./factory add open-factory`, if you want to move a factory in or out.

## 2026-12-28 · review-replies has the whole change reviewed

In a change over 60,000 characters, the agent that checks it was given only the
end and wasn't told. Now it gets all of it. A change over 100,000 characters is
thrown away without a review, and the log says so.

**Do:** run `./factory update review-replies`.

## 2026-12-28 · On Windows, azure-devops takes `az` from `PATH` only

Windows can look for a program in the current folder first. The extension now
runs the `az` on your `PATH`, and never one in the folder the loop is working on.

**Do:** if you run the loop on Windows, run `./factory update azure-devops`.

## 2026-12-27 · Ask a question, or get updates

The repo has GitHub Discussions now: *Q&A* for questions and *Announcements* for
news. README.md, *Support*, says where to ask, and how to hear about each version
by email or in your own Slack.

**Do:** nothing.

## 2026-12-26 · voice keeps its page's key to your own account

Opening the browser could show the page's address, with its key, to anyone else
signed in to the same computer for a moment. The browser now opens a private file
that leads there, deleted within about a minute. A request that never finishes is
also let go after 10 seconds.

**Do:** run `./factory update voice`.

## 2026-12-26 · voice and projects no longer mistake a dead loop for a running one

After a power cut they could say a loop was running when it wasn't, because another
program had its process number by then. In a factory on 2027.01 or later they ask the
loop's own lock. When a loop may be in a container or on another machine, they say
they can't tell, and `voice` won't start a second one.

**Do:** once your factory is on 2027.01, run `./factory update voice` and
`./factory update projects`.

## 2026-12-25 · review-replies works with the loop's new lock

From 2027.01 the loop's lock is more than a file, and `review-replies` lets go of
all of it when it ends. It still works with an older factory.

**Do:** nothing now. With 2027.01, run `./factory update review-replies`.

## 2026-12-24 · A 2026.12 factory still finds projects

It moved into `extensions/`, and a factory on 2026.12 looks for it where it was. A
copy of its `extension.json` stays there, so `add` and `update` work from that
version too, and bring the same files. `azure-devops` moved as well: from 2026.12,
name its source, as the README shows.

**Do:** nothing.

## 2026-12-24 · review-replies stops paying twice for the same comments

With its hook on, `review-replies` started over each time the loop looked for
work: on comments it had already given up on, and on an answer it had prepared
and not sent. With the usual settings that was about once a minute, each time
with new agent sessions. Now a run with no number skips both until someone
comments or pushes again, and finishes a send that failed part way.

**Do:** nothing, unless you added it from `staging`: then `./factory update review-replies`.

## 2026-12-24 · evals: does the loop's reviewer still catch bad work?

A new extension. `./factory evals review` runs your loop's reviewer on seven
made-up changes whose right answer is known, and counts the bad work it missed
apart from the good work it stopped. Save a run and compare the next with it
to try another model or a new rule. `./factory evals keep` turns a review that
went wrong into a case of your own. It asks before it starts any session.

**Do:** `./factory add evals`, then `./factory evals list`.

## 2026-12-24 · findings: from a scanner's report to a checked fix

A new extension, for technical debt and security findings. It reads your
scanner's SARIF report, and its `fix-findings` skill confirms what's real and
drafts a few tickets for the loop. Before a fix's pull request opens, the loop
can scan again: it goes ahead only if the findings are gone, and silencing the
scanner doesn't count.

**Do:** `./factory add findings`, then add the check in its guide to `loop.json`.

## 2026-12-24 · Each extension brings its command to ./factory

In a factory from 2027.01 on, type `./factory voice`, `./factory projects`,
`./factory replies`, `./factory discovery` or `./factory pqc`. The scripts keep
their paths, and an older factory goes on naming them.

**Do:** once your factory has `./factory`, run `./factory update <name>` for each
extension you added before.

## 2026-12-24 · Each extension has its own folder under `extensions/`

An extension's scripts, skills, docs and tests now sit together in
`extensions/<name>/`, laid out as they land in a factory. What a factory gets is
unchanged, but `projects` and `azure-devops` are no longer at their old paths.
`python3 tests/in_skeleton.py <a skeleton clone>` checks and tests them all, and
a new extension needs no change to CI.

**Do:** if `projects` or `azure-devops` is on in your factory, put `extensions/` in
front of its `path` in `factory.json` before you next update it. To add one from a
2026.12 skeleton, name the source: `python3 scripts/extensions.py add projects --from
https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/projects`.

## 2026-12-24 · voice: talk to your factory

A new extension. `python3 scripts/voice.py` opens a page on your own machine
where you talk to Newton, a cartoon mad scientist. Ask what the loop is doing,
why an issue is blocked or anything about the factory, and he answers out loud.
He says when an issue ends. He can start the loop, on your yes, and stop it.
Everything else he does is reading. In Chrome and Edge, speech is turned into
text by the browser maker's service, so the audio leaves your machine; typing
works without it.

**Do:** `python3 scripts/extensions.py add voice --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/voice`.

## 2026-12-24 · review-replies: the loop's pull requests answer their reviews

A new extension. Comment on a pull request the loop opened, and
`python3 scripts/replies.py run <N>` has an agent make the change and draft a
reply to each comment, runs your tests, and has a second agent check both. You
read it with `show` and push and post it with `send`. Only comments by people
who can write to the repo count. It never resolves a thread, approves or merges.

**Do:** `python3 scripts/extensions.py add review-replies --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/review-replies`.

## 2026-12-24 · discovery: find out what the factory could do for a team

A new extension. Ask your agent for a discovery session: it reads a repo and a
few wiki pages, asks ten plain questions, and writes a report of what fits, what
doesn't and what to fix first, with three to five draft tickets. A customer can
run it alone, or with someone leading, and switch between the two. A script
checks that every row in the report's tables cites a real line, page or answer,
and that the notes say the AI model was allowed to read the material.

**Do:** `python3 scripts/extensions.py add discovery --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/discovery`.

## 2026-12-24 · pqc: a post-quantum review of your code

A new extension. Ask your agent for a post-quantum review of a repo: it takes
an inventory of the cryptography, checks each finding in the code, ranks what to
move first and drafts the tickets. The inventory also comes as a CycloneDX 1.6
file, and a gate can block new weak cryptography in CI. It measures against
NIST's October 2026 dates, or NSA's CNSA 2.0 if you ask. It's evidence for a
compliance conversation, not a certificate, and it sees only what's in the repo.

**Do:** `python3 scripts/extensions.py add pqc --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/pqc`.

## 2026-12-23 · Monthly releases

`main` now changes once a month, on the month's last Tuesday, with a version
such as `2027.01` and notes on the
[Releases page](https://github.com/SanvioLabs/sanvio-factory-extensions/releases). An
urgent fix still ships at once, as `2027.01.1`. Until a release, work collects on
`staging`. The jobs that do this run in Sanvio Labs' own repo only, so a copy
skips them.

Files: `.github/release.py`, `.github/workflows/release.yml`,
`.github/workflows/staging-issues.yml`, `.github/workflows/ci.yml`, `README.md`,
`tests/test_release.py`.

**Do:** nothing. To hear about each release, choose **Watch > Custom >
Releases** on the repo.

## 2026-12-22 · azure-devops: the last tag comes off, and a service principal is no longer an error

An item whose only tag was `loop-ready` kept it after its pull request opened:
Azure DevOps accepts an empty tag list and ignores it. The tag now comes off.

The loop logged an ERROR at each start when `az` was signed in as a service
principal, since its token names no account. It now takes work items assigned to
nobody and says nothing, as `docs/azure-devops.md` explains.

**Do:** `python3 scripts/extensions.py update azure-devops`.

## 2026-12-21 · azure-devops: Azure Boards and Azure Repos for the loop

A new extension. With it, your factory's loop takes its work from Azure
Boards and opens its pull requests in Azure Repos. Sign-in goes through
`az login` with your organisation's own Microsoft Entra ID, and no token is
kept. Tags are the loop's labels. Epics and features are worked child by
child in backlog order. Custom fields you name go into the ticket. A work
item hiding text the page doesn't show is never taken. The client came from
Sanvio Factory and is released here under MIT.

**Do:** take the skeleton's release of 2026-12-21 (7) or later, then
`python3 scripts/extensions.py add azure-devops --from
https://github.com/SanvioLabs/sanvio-factory-extensions --path azure-devops`,
and follow the setup lines it prints.

## 2026-12-21 · projects: tested against the skeleton's adapters, and loop-blocked

The skeleton's loop now reaches GitHub through `scripts/adapters/repo/`, and
its blocked label is `loop-blocked`. CI tests `projects` against that release
(`95af83f`), its tests patch the stand-in `gh` where the loop now keeps it,
and the setup lines name `loop-blocked`.

**Do:** take the skeleton's release of 2026-12-21 (7) first, then
`python3 scripts/extensions.py update projects`. Rename the label in each
project's repo with `gh label edit loop:blocked --name loop-blocked`, or keep
the old name with `"blocked_label": "loop:blocked"`.

## 2026-12-21 · projects: separate checkouts, an honest list, and clearer refusals

From an independent review of the extension:

- Each project checks out in a folder of its own even when the factory's
  `loop.json` sets `worktree_dir`: the project's name is added to it. Before,
  two projects could build in each other's checkout.
- `list` asks the lock whether a loop is really running, so one ended by a
  kill or a reboot reads as stopped, and the issue in hand isn't also counted
  as waiting.
- A `test_timeout` of NaN or infinity is refused, and so is a missing factory
  `AGENTS.md` or a rules file that isn't UTF-8, each in one line.

**Do:** `python3 scripts/extensions.py update projects`.

## 2026-12-21 · projects: the loop on each repo under projects/

The first extension in this repo. `scripts/projects.py run <name>` runs the
skeleton's loop on `projects/<name>`, with the factory's `AGENTS.md` first in
every prompt and the project's state in `.loop/projects/<name>/`. A project's
own `loop.json` sets `test_command` and may set only `test_timeout`, `base`
and the two labels. Needs a skeleton whose `scripts/loop.py` takes a state
folder and a preamble (skeleton #20).

**Do:** `python3 scripts/extensions.py add projects --from
https://github.com/SanvioLabs/sanvio-factory-extensions --path projects`, then
follow its setup lines.
