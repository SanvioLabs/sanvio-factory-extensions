# Sanvio Factory extensions

Built and maintained by [Sanvio Labs](https://sanviolabs.com).

Optional add-ons for the [Sanvio Factory Skeleton](https://github.com/SanvioLabs/sanvio-factory-skeleton), a starter repo
whose loop hands GitHub issues to an AI coding agent and opens a pull request
for each. Each folder in [`extensions/`](extensions/) is one add-on, an *extension*, that a
factory turns on with a pull request and can take out the same way.

| Extension | Does |
|---|---|
| [`agents`](extensions/agents/) | Builds with OpenCode, Goose, GitHub Copilot CLI or Kiro in place of Claude Code, each held to the issue's checkout, and plans and reviews with a model on your own machine. [Its guide](extensions/agents/docs/agents.md) has how |
| [`azure-devops`](extensions/azure-devops/) | Runs your factory's loop on Azure Boards and Azure Repos instead of GitHub, or Azure Boards with code on GitHub. Sign-in is your organisation's own, through `az login`. Epics and features are worked child by child in backlog order, and custom fields can go into the ticket. [Its guide](extensions/azure-devops/docs/azure-devops.md) has how |
| [`jira`](extensions/jira/) | Runs your factory's loop on a Jira Cloud project, with your code on GitHub. A label queues a ticket, epics are worked child by child in backlog order, and the loop never changes a ticket's status. Needs a factory on 2027.01 or later. [Its guide](extensions/jira/docs/jira.md) has how |
| [`monitor`](extensions/monitor/) | Shows what your factory's loop is doing, on a page on your own machine: a column for each step, and one for what waits on you. You can put an issue on the loop, start it and stop it there. It needs 2027.01. [Its guide](extensions/monitor/docs/monitor.md) has how |
| [`kanban`](extensions/kanban/) | Keeps one `kanban:` label on each ticket, Backlog, Ready, Building, Blocked, Review or Done, so a board in your tracker shows where the loop has it. Touches no other label. Its hooks need 2027.01. [Its guide](extensions/kanban/docs/kanban.md) has how |
| [`voice`](extensions/voice/) | Lets you talk to your factory: a page on your own machine that listens, answers out loud, and starts the loop when you say yes. [Its guide](extensions/voice/docs/voice.md) has how |
| [`discovery`](extensions/discovery/) | Shows a team where the factory could help: reads a repo and wiki pages, asks ten questions, and writes a report with a source for every claim and draft tickets. Run it alone or with someone leading. [Its guide](extensions/discovery/docs/discovery.md) has how |
| [`pqc`](extensions/pqc/) | Reviews a repo's cryptography for what a quantum computer would break: an inventory, a ranked review with draft tickets, a gate on new weak cryptography, and a check of a server's TLS key exchange. [Its guide](extensions/pqc/docs/pqc.md) has how |
| [`evals`](extensions/evals/) | Tests your loop's reviewer: hands it changes whose right answer is known and says which it got wrong, so you can compare two models or check an edit to your rules. [Its guide](extensions/evals/docs/evals.md) has how |
| [`findings`](extensions/findings/) | Works down a scanner's report, for technical debt or security: picks what's real, drafts a few tickets for the loop, and scans again before a fix's pull request opens. [Its guide](extensions/findings/docs/findings.md) has how |
| [`open-factory`](extensions/open-factory/) | Writes your factory out in the [Open Factory Spec](https://github.com/warpdotdev/open-factory-spec)'s format so another tool can read it, or brings in a factory from there or from Warp Factories, each with a report of what didn't carry. [Its guide](extensions/open-factory/docs/open-factory.md) has how |
| [`usage`](extensions/usage/) | Shows what the loop's agents, and your own sessions once you turn that on, used and about what it cost, by issue, step, agent, model, repo or day, and marks each figure as reported or estimated. Needs version 2027.01 of the factory. [Its guide](extensions/usage/docs/usage.md) has how |
| [`projects`](extensions/projects/) | Lets your factory's loop work issues in your other code repos, not only its own: clone a repo into the factory's `projects/` folder and the loop takes its issues, with your factory's rules in every prompt. [Its guide](extensions/projects/docs/projects.md) has how |
| [`aws-code-review`](extensions/aws-code-review/) | Keeps AWS's own code review agents on your factory's rules, by writing the files they read. Can also have the AWS Security Agent scan each change in your own AWS account before its pull request opens. Needs `security-review`. [Its guide](extensions/aws-code-review/docs/aws-code-review.md) has how |
| [`aws-well-architected-review`](extensions/aws-well-architected-review/) | Reviews a system on AWS against the Well-Architected Framework: reads the infrastructure code, asks what code can't show, and writes a report with a source for every answer and up to five draft tickets. Can add AWS's own automated review. [Its guide](extensions/aws-well-architected-review/docs/well-architected.md) has how |
| [`security-review`](extensions/security-review/) | Reads each change the way an attacker would before its pull request opens, and sends what it finds back to be fixed. Also reviews a branch or a whole repo when you ask. [Its guide](extensions/security-review/docs/security-review.md) has how |
| [`review-replies`](extensions/review-replies/) | Answers review comments on the loop's pull requests: makes the change, drafts each reply, checks both, and sends when you say so. [Its guide](extensions/review-replies/docs/review-replies.md) has how |
| [`tickets`](extensions/tickets/) | Turns a rough idea into one ticket the loop can build, asking what it can't tell, or splits a spec into tickets: one, or one per phase under a parent the loop works in order. It shows you every draft before it creates any. [What it follows](extensions/tickets/steering/tickets.md) |

The skeleton's other extension, workflows, lives in
[Sanvio Factory](https://github.com/SanvioLabs/sanvio-factory), beside the files it installs.

## Turn one on

From your factory's root, on a machine where `gh` is signed in:

```bash
./factory add projects
```

That opens a pull request in your factory that copies the extension's files in.
Merge it, then do the setup lines it lists. `./factory remove projects` takes it
out the same way, and `./factory` lists the commands your extensions bring.

A factory from before 2027.01 has no `./factory`, and finds only `projects` by
name. For any other, name the source too:

```bash
python3 scripts/extensions.py add projects
python3 scripts/extensions.py add voice --from https://github.com/SanvioLabs/sanvio-factory-extensions --path extensions/voice
```

Your factory's `scripts/loop.py` needs to be from the
skeleton's `main` of 2026-12-21 or later; `projects.py` says so if it's older.

## What an extension's folder holds

An `extension.json`, which lists every file and where it goes, and the files
themselves, laid out as they land in a factory: `scripts/`, `skills/`, `docs/`,
`examples/` and `tests/`. Nothing about an extension lives outside its folder.
The `projects/` folder at the root holds only a copy of that extension's
`extension.json`: a 2026.12 factory looks for it there. An extension's `commands`
name what a person types after `./factory`, such as `./factory voice`. Its `hooks`
are the ones it offers the loop, each off until a person turns it on. Its `modes`
say how much it can do without a person.

## Reviewed

[`reviews.json`](reviews.json) has an entry for each extension, and says which a
person has reviewed and at which commit. Reviewed means a person read every file
in that extension's folder at that commit, ran its tests, and checked what it can
reach: the files it writes, the commands it runs, and the services it talks to.
It doesn't promise there are no bugs. A review holds only while the folder stays
as it was at that commit. Once the folder changes, the review no longer counts
until someone reviews it again.

Only a person records a review, never an agent. Commit first, then, from this
repo's root:

```bash
python3 tests/reviews.py record voice --by your-github-login
python3 tests/reviews.py list    # the reviews that still hold, as JSON
python3 tests/reviews.py check   # what CI runs
```

`record` refuses while that folder has uncommitted changes. `workflows` lives in
another repo, so its `record` also takes `--commit` with the full id of the
commit you reviewed.

A person sets each entry's `author` and `category`, and the list of
`categories`. A new entry can leave the first two empty: `check` names them as
waiting on a person without failing, and `record` refuses that entry.

## Tests

Each extension's tests run inside a skeleton, as they do in a factory that
turned it on. CI checks the skeleton out at the commit named in
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) and runs them on Linux, macOS and
Windows. When the skeleton's loop changes, that commit moves with it.

A pull request tests the extensions it changes and those that depend on them. One
that changes the tests' own tools or the skeleton's commit tests every extension,
and so does each merge to `staging` and each release. If your tests use another
extension without requiring it, add the pair to `USES` in
[`tests/in_skeleton.py`](tests/in_skeleton.py). To run them yourself:

```bash
git clone https://github.com/SanvioLabs/sanvio-factory-skeleton.git skeleton
python3 tests/in_skeleton.py skeleton            # every extension
python3 tests/in_skeleton.py skeleton projects   # one
```

It copies the files into that clone, so use one you can throw away. It also
fails on a file that `extension.json` doesn't list. The `azure-devops` tests
never reach Azure DevOps, nor the `jira` ones Jira: they run against a fake on
`127.0.0.1`. In a skeleton from before 2027.01 most of the `jira` tests are
skipped, since the extension refuses to run there.

## Support

Best effort, with no service level. A new version reaches `main` on the last
Tuesday of each month, and an urgent fix as soon as it's ready; older versions
get none.

### Get help

- **A question about an extension:** ask in [Q&A](https://github.com/SanvioLabs/sanvio-factory-extensions/discussions/categories/q-a).
  Say which extension, what you ran, what you expected and what happened. It's
  public, so leave out keys, customers' details and anything private.
- **A question about the factory or its loop:** ask in [the skeleton's Q&A](https://github.com/SanvioLabs/sanvio-factory-skeleton/discussions/categories/q-a).
- **Something broken:** open [an issue](https://github.com/SanvioLabs/sanvio-factory-extensions/issues).
- **A security problem:** report it privately, as [`SECURITY.md`](SECURITY.md) says.

Opening a pull request? Send it to `staging`.

### Get updates

- **By email or on GitHub:** choose **Watch > Custom** at the top of the repo.
  *Releases* tells you about each new version, and *Discussions* about every
  announcement and question.
- **In your own Slack:** add Slack's [RSS app](https://slack.com/help/articles/218688467-Add-RSS-feeds-to-Slack),
  then send this in the channel you want. It posts each new version there.

  ```text
  /feed subscribe https://github.com/SanvioLabs/sanvio-factory-extensions/releases.atom
  ```

The [Releases page](https://github.com/SanvioLabs/sanvio-factory-extensions/releases)
says what each version changes.

Each release carries one small file per extension, and GitHub counts each
download of one; the count is public. Nothing is sent to Sanvio Labs.

## Licence

MIT ([`LICENSE`](LICENSE)), for this repo. Each extension's source repo
carries its own licence.
