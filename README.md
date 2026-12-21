# Sanvio Factory extensions

Built and maintained by [Sanvio Labs](https://sanviolabs.com).

Optional add-ons for the [Sanvio Factory Skeleton](https://github.com/SanvioLabs/sanvio-factory-skeleton), a starter repo
whose loop hands GitHub issues to an AI coding agent and opens a pull request
for each. Each folder here is one add-on, an *extension*, that a factory
turns on with a pull request and can take out the same way.

| Extension | Does |
|---|---|
| [`projects/`](projects/) | Lets your factory's loop work issues in your other code repos, not only its own: clone a repo into the factory's `projects/` folder and the loop takes its issues, with your factory's rules in every prompt. [`docs/projects.md`](docs/projects.md) has how |

The skeleton's other extension, workflows, lives in
[Sanvio Factory](https://github.com/SanvioLabs/sanvio-factory), beside the files it installs.

## Turn one on

From your factory's root, on a machine where `gh` is signed in:

```bash
python3 scripts/extensions.py add projects --from https://github.com/SanvioLabs/sanvio-factory-extensions --path projects
```

That opens a pull request in your factory that copies the extension's files
in. Merge it, then do the setup lines it prints. `remove projects` takes it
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

## Support

Best effort, with no service level. Fixes land on `main` only. Report a
security problem privately, as [`SECURITY.md`](SECURITY.md) says, not in an issue.

## Licence

MIT ([`LICENSE`](LICENSE)), for this repo. Each extension's source repo
carries its own licence.
