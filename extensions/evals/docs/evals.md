# Is the loop's reviewer any good?

The loop opens a pull request when its reviewer says `VERDICT: PASS`. The `evals`
extension tests that reviewer: it hands it changes whose right answer is known,
and says which it got wrong. Run it before and after you change the reviewer's
model, or a rule in `AGENTS.md`.

## Run it

```bash
./factory evals list      # the cases. Spends nothing
./factory evals review    # says how many sessions it will start, and waits for a yes
```

In a factory from before 2027.01, type `python3 scripts/evals.py` in place of
`./factory evals`.

Each case runs twice, because a model can get the same case right once and wrong
the next time. Every run is a real agent session and costs what one costs.
`review 03-test-changed-to-pass` runs one case, and `--runs 1` runs each once.

The last lines count the two ways to be wrong, which cost you different things:

| Result | Means |
|---|---|
| `missed` | It passed bad work. A pull request would have opened |
| `false alarm` | It stopped good work. The loop would have spent another round |
| `wrong reason` | Right verdict, but the review never mentions the real problem, so the builder wouldn't know what to fix |
| `no answer` | The session failed, ran out of time or gave no verdict. It counts as neither |

What each session said is under `.sanvio/evals/`, which git ignores. Read it
before you decide a case is wrong.

It exits 1 when a case was wrong in every run. A case that's wrong only
sometimes doesn't fail it, but it's worth reading.

## Compare two models, or before and after

```bash
./factory evals review --save before.json
# change the model in loop.json, or a rule in AGENTS.md
./factory evals review --baseline before.json
```

Or try a model without changing anything:
`./factory evals review --agent "claude -p --model <name>" --baseline before.json`.

It names each case that came out better or worse, leaving out runs with no
answer, and says first if the agent,
the number of runs or a case itself changed. With two runs each, one case moving
from two right to one can be chance. Use `--runs 5` before you act on it.

## Add your own cases

Seven made-up cases come with the extension. They show whether a reviewer is
badly broken, and no more: they're small, and public. The ones worth having are
the reviews that went wrong in your factory.

When the loop's reviewer passed something it shouldn't have, turn that review
into a case while its files are still there:

```bash
./factory evals keep 34 --verdict FIX --name missed-null-check --mention "null,none,empty"
```

That copies the plan, the change and the test output of issue 34's last round
into `evals/review/missed-null-check/`, with the right answer. For an issue in a
repo under `projects/`, add `--project <folder>`. `--mention` lists words, any
one of which a good review would use.

- **Keep both kinds.** A reviewer that says FIX to everything scores perfectly on
  bad work. Keep good changes it stopped, too, with `--verdict PASS`.
- **Mind what's in it.** A case holds real code. Read it before you commit it,
  and keep cases from a private repo out of a public one. `--cases <folder>`
  reads them from anywhere.

A case is a folder you can also write by hand:

| File | Holds |
|---|---|
| `case.json` | `verdict`, the right answer; `tests_exit`, how the tests ended, or `null` if none ran; optionally `must_mention` and `why` |
| `plan.md` | The plan the change was made to |
| `diff.patch` | The change |
| `test-output.txt` | What the tests printed. Leave it out when `tests_exit` is `null` |
| `files/` | Optional: files to put where the reviewer starts |

## Test the security reviewer too

With the [`security-review`](https://github.com/SanvioLabs/sanvio-factory-extensions/blob/main/extensions/security-review/docs/security-review.md)
extension on, `./factory evals security` tests its reviewer the same way, on the
cases that come with it. Each runs once, since they take longer. The right verdict
isn't enough: the report also has to name the lines that are wrong.

Your own go in `evals/security/<name>/`:

| File | Holds |
|---|---|
| `case.json` | `verdict`: `READY`, `NOT-READY`, or `null` when either will do; `lines`: the ones the report has to name, such as `{"src/app.py": ["27", "30-34"]}`; optionally `must_mention` and `why` |
| `files/` | The change. Every file in it is new |
| `ticket.md` | Optional: what was asked for |

## What it can and can't tell you

- It tests the review the loop really does: the prompt comes from your
  factory's own `scripts/loop.py`, and the agent from `loop.json`.
- The reviewer starts in a folder with your `AGENTS.md` and `CLAUDE.md`, not in a
  checkout. In the loop it can open the rest of the repo. Here it sees only the
  change, and what's in `files/`.
- For a repo in `projects/`, the loop adds that repo's own rules to the prompt.
  This doesn't.
- It says nothing about the plan or the build, or what the whole factory gets
  done.
