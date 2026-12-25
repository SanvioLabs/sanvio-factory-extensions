# From a scanner's report to a checked fix

The `findings` extension takes the list your scanner writes and works it down:
it helps you pick what to fix, drafts a few tickets for the loop, and scans
again before a fix's pull request opens. Use it for technical debt, for security
findings, or both.

It brings no scanner. Use the one you have, if it can write SARIF 2.1.0, a
standard format for reports.

## Work through a report

Run your scanner on a repo, then read its report in:

```bash
cd projects/app && ruff check --output-format sarif --output-file /tmp/app.sarif . ; cd ../..
./factory findings read /tmp/app.sarif --in projects/app --kind debt
```

`--in` is the top folder of a git clone: `projects/app`, or `.` for the factory
itself. `--kind` is `debt` or `security`. Leave it out and it's `security`, the
more careful of the two.

Then ask your agent to "work through the findings". The
[`fix-findings`](../skills/fix-findings/SKILL.md) skill reads the code behind
each one, drops those that aren't real, drafts at most five tickets, and asks
which to open. You add `loop-ready` yourself, as for any ticket.

By hand:

| Command | Does |
|---|---|
| `./factory findings list` | What's saved, by rule, most serious first |
| `./factory findings list --rule F401` | Each finding of one rule, with its ID |
| `./factory findings draft <id> <id>` | One ticket, for up to 10 findings of one rule |

Read a newer report from the same tool, and it says how many findings are new,
gone and still there.

In a factory from before 2027.01, type `python3 scripts/findings.py` in place of
`./factory findings`.

## Have the loop check each fix

Without this step, nothing scans again: you have only the tests and the
reviewer. First name your scan command in the factory's `loop.json`:

```json
{
  "findings": {"scans": {"acme/app": {
    "ruff": "ruff check --output-format sarif --output-file {report} ."
  }}}
}
```

- `acme/app` is the repo on GitHub. `ruff` is the tool's name as `read` prints it.
- The command runs in a clean copy of the repo. `{report}` becomes the path to
  write to.

Then turn the hook on, stop the loop and start it again. `on` shows what will run
and asks, and it refuses while `loop.json` names no scan:

```bash
./factory hooks on findings
```

Name a scan for every repo you make tickets in: a ticket from any other is
blocked. In a factory from before 2027.02, add the hook to `loop.json` by hand
instead, with `py -3` for `python3` on Windows if you need it:

```json
{"hooks": [{"at": "pre:scale", "run": "python3 scripts/findings.py verify", "timeout": 900, "on_fail": "block"}]}
```

Before each pull request, the hook looks for the `Findings:` line the ticket was
drafted with. If there is one, it scans the commit the work started from and the
commit with the fix. **It passes only if the findings the ticket names are gone,
and the rule's number fell by at least that many, in their files and in the whole
repo.** So renaming a variable, moving the problem to another file, or fixing
different findings of the same rule doesn't pass. Nor does a file the scanner can
no longer read, such as one with a syntax error.

If it fails, no pull request opens. The issue is blocked, and the reason is in
`hooks.txt`, in the issue's folder under `.loop/`. A ticket with no `Findings:`
line passes, and `hooks.txt` says nothing was checked.

To have the builder try again by itself, add your scanner to that repo's
`test_command` too.

Check a fix by hand with
`./factory findings verify --issue 12 --checkout <folder>`. It reads what's
committed there.

## Silencing the scanner fails

The check also fails if the change:

- adds or changes an ignore comment, such as `noqa`, `nosec`, `eslint-disable` or `NOSONAR`
- changes the scanner's settings, a baseline or `.gitignore`

Sometimes that's the right answer. A person decides, and opens that pull request
themselves.

## Secrets, and public repos

- **A secret in the code gets no ticket.** Replace it where it was issued first.
  A commit that takes it out leaves it in the history. `list` shows these apart.
- **Some scanners copy the secret into their report.** Gitleaks does, unless you
  add `--redact`. Delete the report once it's read.
- **A security ticket in a public repo shows the hole to everyone** before it's
  fixed. `draft` warns, and goes on only after a person's yes.
- Only the tool, rule, severity, path and line are kept, in `.sanvio/findings/`,
  which git ignores. Treat that as sensitive too: it lists your weak points.

## What it can't do

- Tell you a fix is good. It says the scanner no longer finds the problem. The
  tests and a person's review say the rest.
- See a problem the fix brings in under another rule. The next report shows it.
- Read a report that isn't SARIF 2.1.0. Of four tools tried in December 2026,
  Ruff, Semgrep and Gitleaks write it, and Bandit doesn't as installed.
- Check tickets on Azure DevOps. There, paste the drafted ticket in yourself and
  leave the hook off: with it on, every issue is blocked.
- Contain your scanner. It runs on this machine, as you, on code an agent wrote,
  and some scanners run a repo's own settings files as code.
