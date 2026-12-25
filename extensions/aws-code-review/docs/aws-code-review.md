# Work with AWS's code review agents

AWS has two agents that review code: the AWS Security Agent and the AWS DevOps
Agent. Neither reads your factory's rules. So they raise what your team has
already accepted, and miss what your factory looks for.

The `aws-code-review` extension does two things about it:

1. **Writes the files they read**, from one set of rules. This never calls AWS.
2. **Has the Security Agent scan each change before its pull request opens**, if you
   turn that on. This uploads your code to your own AWS account.

It needs the `security-review` extension on first, since it uses the same list of
what to look for.

## Write their files

```bash
./factory aws-code-review security --project projects/app
./factory aws-code-review devops --project projects/app --out aws-setup
./factory aws-code-review pack --out aws-setup/pack
```

In a factory from before 2027.01, type `python3 scripts/aws_code_review.py` in place
of `./factory aws-code-review`.

| Command | Writes | What to do with it |
|---|---|---|
| `security` | `.awssecurityagent/filtering.md`: what the Security Agent leaves out | Merge it to the repo's main branch, the only place the agent reads it. So a pull request can't loosen its own review |
| `devops` | `.aws-code-review.yaml`: a deep review for pull requests into the repo's `base` branch, a quick one for the rest | Merge it to each branch that takes pull requests |
| `devops --out` | `instructions.md`: what the DevOps Agent may do, and what done means | Paste it in the Agent Space's settings |
| `pack` | One file for each thing to look for | Add each to a requirement pack in the Security Agent, one at a time: uploading a document replaces the whole pack. AWS also asks for a domain and how to judge it |

`--check` on the first two writes nothing, and exits 1 with the difference when a copy
isn't what the rules would write.
[`aws-review-drift.yml`](../examples/ci/aws-review-drift.yml) does that on the repo's `main`,
after each merge and once a week. It doesn't run on pull requests: it needs a key that
reads your factory, and a branch could change the workflow to take the key.
Keep each clone's folder named as its repo is, or CI and your machine disagree.

AWS has limits: 20 accepted findings of 500 characters and 1,000 paths in
`filtering.md`, 500 characters for a thing to look for, 25 KB of instructions. Past
one, nothing is written and the rule is named.

## The rules

| File | Holds |
|---|---|
| [`steering/review-rules.json`](../steering/review-rules.json) | What to look for (`look-for`) and what an agent may not do (`boundary`). It comes with the extension. If you edit it, updates keep your version |
| `steering/review-exceptions.json` | Findings your team accepts (`ignore`). It's yours: updates and `remove` leave it alone |

To accept a finding instead of fixing it:

```bash
./factory aws-code-review except --finding "No rate limit on /health" --reason "It returns a constant" --project app
```

It opens an issue in your factory's repo, then adds the finding with your reason and
a date to look again, 90 days on. On a public repo it refuses, since the issue would
publish the weakness: `--public-ok` goes ahead. Then run `security` again and merge
the new file.

`./factory aws-code-review due` lists those past their date. They stay accepted until
you take them out. An entry can also have `"skip": ["generated/**"]`, paths the
Security Agent never reads.

## Scan each change before its pull request

**It sends your code to AWS.** Every committed file in the repo and the change go to a
bucket in your own account. When the scan is over both are deleted.

These are left out: links, submodules, files git ignores, and files whose name or
content says they hold a secret (`.env`, keys, Terraform state and variables, and the
usual AWS, GitHub, Slack, Stripe and Google keys). That catches the common ones, not
every one. If the change itself touches one of those files, other than to delete it,
nothing is uploaded and the issue blocks: a clean result would say nothing about that file.

A change to `.awssecurityagent/` isn't sent either, so no change can loosen its own scan.
Read those yourself.

### Set it up in AWS

A person does this once, with an administrator's sign-in.

1. **A bucket** in the Security Agent's region, with public access blocked and a
   lifecycle rule that deletes everything after a day. The rule is for the day a
   machine loses power half way.
2. **An Agent Space** with that bucket connected and code review on.
   [AWS's guide](https://docs.aws.amazon.com/securityagent/latest/userguide/enable-code-review-scan.html)
   has the steps, and makes the role the agent reads the bucket with.
3. **A code review** that reads one file from the bucket. Nothing is there yet: each
   scan puts it there and takes it away.

   ```bash
   aws securityagent create-code-review --title sanvio-factory-app \
     --agent-space-id <agent space> --service-role <the role's ARN> \
     --assets '{"sourceCode": [{"s3Location": "s3://acme-code-review/app/source.zip"}]}' \
     --validation-mode DISABLED --code-remediation-strategy DISABLED --max-task-hours 1
   ```

   Make one for each repo, each with its own folder in the bucket. Two scans can't
   share one.
4. **A sign-in** for the machine that runs the loop, with only this:

   | Allow | On |
   |---|---|
   | `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`, and `s3:DeleteObjectVersion` if the bucket keeps versions | `arn:aws:s3:::acme-code-review/app/*` |
   | `s3:ListBucket`, so AWS says "not there" and not "not allowed" | `arn:aws:s3:::acme-code-review` |
   | `securityagent:BatchGetCodeReviews`, `ListCodeReviewJobsForCodeReview`, `StartCodeReviewJob`, `StopCodeReviewJob`, `BatchGetCodeReviewJobs`, `ListFindings`, `BatchGetFindings` | The Agent Space's ARN |

### Turn it on

In the factory's `loop.json`:

```json
{"aws_code_review": {"acme/app": {
  "profile": "acme-review",
  "region": "us-east-1",
  "agent_space": "<agent space>",
  "code_review": "<code review>",
  "bucket": "acme-code-review",
  "max_task_hours": 1
}}}
```

`acme/app` is the repo on GitHub. `profile` is the name of a sign-in the `aws` command
already knows on this machine. No key goes in this file. To leave a repo out, give it
`false`: one that isn't named blocks, so none is skipped by accident.

```bash
./factory aws-code-review scan projects/app --dry-run   # checks the sign-in and the code review
./factory hooks on security-review                      # if it isn't on: it's cheaper, so it goes first
./factory hooks on aws-code-review                      # needs a factory on 2027.02
```

The dry run uploads nothing, so it can't tell whether the sign-in may upload and delete.

Then stop the loop and start it again. From then on, once a round's tests and review
pass and `security-review` has no serious finding:

| The scan | What happens |
|---|---|
| Finds nothing High or Critical | The pull request opens |
| Finds something High or Critical | It goes to the builder, who gets another round. After `max_rounds` the issue blocks |
| Can't start, fails, hits its cap or takes over 45 minutes | The issue blocks: nobody scanned it |

AWS says a scan of a change takes 5 to 15 minutes. The report is
`aws-code-review.md` in `.loop/issue-<number>/`, and nothing it says is posted. A
change that only touches `.md` files isn't scanned, unless an agent follows them.

A finding AWS gave no level counts as High. If a run is killed half way, the next one
stops its scan and deletes its uploads first. When it can't, it says what's left and where.

To scan a branch yourself, run `scan` without `--dry-run`. It says what would go, and
waits for a yes.

### What it costs

One scan for each round that gets that far. **`max_issue_cost_usd` doesn't count it.**

AWS's own pages don't agree on the price. On 2026-12-24
[the Security Agent's page](https://docs.aws.amazon.com/securityagent/latest/userguide/pricing.html)
said code review is free while in preview, and
[AWS Continuum's page](https://aws.amazon.com/security-agent/pricing/) listed prices for
finding code vulnerabilities. Check yours before you turn it on, and look at the bill after
the first scan. The scan refuses to start unless the code review has a cap
(`maxTaskHours`) at or under your `max_task_hours`.

## What it can and can't do

- **The scan hasn't been run against a real AWS account yet.** It's written from AWS's
  documentation, its commands were checked against the `aws` command, and it's tested
  against a stand-in.
- **AWS doesn't say** whether the upload should be the code before or after a change. It
  gets the code after, with the repo's `.awssecurityagent/` as it was before.
- **AWS doesn't say** how long it keeps its own copy of what it scans. Another of its
  tools, which makes its own bucket, says uploads there are deleted after 30 days.
- **A scan returns at most 30 findings,** AWS says, the most serious first.
- **It only starts the Security Agent.** AWS gives a script no documented way to start the
  DevOps Agent on a branch, so that one still reviews the open pull request.
- **It can miss things,** as any reviewer can. A clean scan isn't proof.
