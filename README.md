# Sanvio Factory extensions

Built and maintained by [Sanvio Labs](https://sanviolabs.com).

Optional add-ons for the [Sanvio Factory Skeleton](https://github.com/SanvioLabs/sanvio-factory-skeleton), a starter repo
whose loop hands GitHub issues to an AI coding agent and opens a pull request
for each. Each folder here is one add-on, an *extension*, that a factory
turns on with a pull request and can take out the same way.

| Extension | Does |
|---|---|
| [`azure-devops/`](azure-devops/) | Runs your factory's loop on Azure Boards and Azure Repos instead of GitHub, or Azure Boards with code on GitHub. Sign-in is your organisation's own, through `az login`. Epics and features are worked child by child in backlog order, and custom fields can go into the ticket. [`docs/azure-devops.md`](docs/azure-devops.md) has how |
| [`voice/`](voice/) | Lets you talk to your factory: a page on your own machine that listens, answers out loud, and starts the loop when you say yes. [`docs/voice.md`](docs/voice.md) has how |
| [`discovery/`](discovery/) | Shows a team where the factory could help: reads a repo and wiki pages, asks ten questions, and writes a report with a source for every claim and draft tickets. Run it alone or with someone leading. [`docs/discovery.md`](docs/discovery.md) has how |
| [`pqc/`](pqc/) | Reviews a repo's cryptography for what a quantum computer would break: an inventory, a ranked review with draft tickets, and a gate on new weak cryptography. [`docs/pqc.md`](docs/pqc.md) has how |
| [`projects/`](projects/) | Lets your factory's loop work issues in your other code repos, not only its own: clone a repo into the factory's `projects/` folder and the loop takes its issues, with your factory's rules in every prompt. [`docs/projects.md`](docs/projects.md) has how |
| [`review-replies/`](review-replies/) | Answers review comments on the loop's pull requests: makes the change, drafts each reply, checks both, and sends when you say so. [`docs/review-replies.md`](docs/review-replies.md) has how |

The skeleton's other extension, workflows, lives in
[Sanvio Factory](https://github.com/SanvioLabs/sanvio-factory), beside the files it installs.

## Turn one on

From your factory's root, on a machine where `gh` is signed in:

```bash
python3 scripts/extensions.py add projects --from https://github.com/SanvioLabs/sanvio-factory-extensions --path projects
```

Or `add azure-devops ... --path azure-devops` for Azure DevOps. That opens a
pull request in your factory that copies the extension's files in. Merge it, then do the setup lines it prints. `remove projects` takes it
out the same way. Your factory's `scripts/loop.py` needs to be from the
skeleton's `main` of 2026-12-21 or later; `projects.py` says so if it's older.

## Tests

Each extension's tests run inside a skeleton, as they do in a factory that
turned it on. CI checks the skeleton out at the commit named in
[`.github/workflows/ci.yml`](.github/workflows/ci.yml), copies the files in and runs them on
Linux, macOS and Windows. When the skeleton's loop changes, that commit moves
with it. To run them yourself, in a shell such as bash or Git Bash:

```bash
git clone https://github.com/SanvioLabs/sanvio-factory-skeleton.git skeleton
cp scripts/projects.py skeleton/scripts/
cp tests/test_projects.py skeleton/tests/
cd skeleton && python3 -m unittest tests.test_projects
```

For `voice`, copy `scripts/voice.py`, `scripts/voice.html` and
`tests/test_voice.py` the same way, then run `python3 -m unittest tests.test_voice`.

For `review-replies`, copy `scripts/replies.py` and `tests/test_replies.py` the
same way, then run `python3 -m unittest tests.test_replies`.

For `discovery`, copy `scripts/discovery.py` and `tests/test_discovery.py` the
same way, then run `python3 -m unittest tests.test_discovery`.

For `pqc`, copy `scripts/pqc.py` and `tests/test_pqc.py` the same way, then run
`python3 -m unittest tests.test_pqc`.

For `azure-devops`, copy `scripts/adapters/repo/azure_devops.py` into the
skeleton's `scripts/adapters/repo/`, and `tests/test_azure_devops.py` and
`tests/fake_azure_devops.py` into its `tests/`, then run
`python3 -m unittest tests.test_azure_devops`. Nothing reaches Azure DevOps:
the tests run against a fake on `127.0.0.1`.

## Support

Best effort, with no service level. A new version reaches `main` on the last
Tuesday of each month, and an urgent fix as soon as it's ready; older versions
get none. The [Releases page](https://github.com/SanvioLabs/sanvio-factory-extensions/releases)
says what each one changes. Report a security problem privately, as
[`SECURITY.md`](SECURITY.md) says, not in an issue.

Opening a pull request? Send it to `staging`.

## Licence

MIT ([`LICENSE`](LICENSE)), for this repo. Each extension's source repo
carries its own licence.
