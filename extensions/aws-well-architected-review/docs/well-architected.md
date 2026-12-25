# Review a system against the AWS Well-Architected Framework

The [Well-Architected Framework](https://docs.aws.amazon.com/wellarchitected/latest/framework/welcome.html)
is AWS's list of what to ask about a system: 50 questions in six pillars. The
`aws-well-architected-review` extension goes through them with you. It reads your
infrastructure code, asks you what code can't show, and writes a report where
every answer says where it came from.

**It isn't a review by AWS, or a certificate,** and AWS hasn't endorsed it. Use it a
few times a year, or before something important, and not on each pull request.

## Run one

Clone the repo that holds your Terraform, CloudFormation or CDK code into
`projects/`, then ask your agent for a "Well-Architected review". The
[`well-architected-review`](../skills/well-architected-review/SKILL.md) skill
takes it from there. It needs no AWS account. You can stop and carry on later.

## What you get

Everything is in `.sanvio/well-architected/<name>/`, which git ignores:

| File | Holds |
|---|---|
| `report.md` | What's at risk, worst first; what nobody knows; what's in good shape; each with a file and line, or the role of who said it |
| `ticket-1.md` onwards | Up to five draft tickets, for the worst of it |
| `summary.md` | The three sentences at the top of the report |
| `review.json` | The answers. The report is written from this |
| `facts.md` | What the code declares, and where |
| `upload.txt` | If you ran AWS's own review, every file it was sent |

The report lists your weak points, so it stays on your machine until you move it.

## Why you can trust it, and how far

```bash
./factory well-architected check <name>
```

That fails on an answer with no source, a file or line that isn't there, a risk
with no explanation, a high risk left without a ticket when a lesser one has one,
and a report that no longer says what the record says. A question nobody answered
is listed as not known, and never counted as fine. There's no score, because a
score would hide those.

It can't check that the line supports the answer. Someone who knows the system
should read the report.

## Add AWS's own review

AWS has an automated review of infrastructure code, part of what it calls
[Well-Architected optimization](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization-architecture-reviews.html).
If you've set it up, this can start one and put what it says in your report, marked
as AWS's. What AWS's pages said on 2026-12-24:

- It needs a Business+ support plan or higher.
- It covers four pillars: security, reliability, performance and cost.
- It names no file or line, so check each point against the code.
- It keeps its results in the region you choose, and may process your code in
  another one.
- The pages give no price.

**Set it up in AWS first,** following
[AWS's guide](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization-getting-started.html):
an optimization profile, its two read-only roles, and a bucket in the same region.
Then in `loop.json`, under the repo's folder:

```json
{"well_architected": {"projects/app": {
  "profile": "acme-review",
  "region": "us-east-1",
  "agent_profile": "arn:aws:wellarchitected:us-east-1:111122223333:agent-profile/acme",
  "bucket": "acme-well-architected"
}}}
```

`profile` is the name of a sign-in on this machine that the `aws` command already
knows. No key or password goes in this file. Then:

```bash
./factory well-architected aws <name>
```

It shows the files it would upload and where, and waits for a yes. It uploads only
committed infrastructure code, and only to a bucket the same AWS account owns. It
leaves out Terraform state, variable files and `.env` files. It refuses if a line in
the rest looks like an AWS, GitHub, Slack, Stripe or Google key, a private key, or a
password, secret or API key written out. That catches the common ones and not every
one, so read the list before you say yes. From a CDK app it takes `cdk.json` and the
code that imports the CDK. It deletes the upload when the review is over. If you stop waiting, run the same command later to collect the result.

The sign-in needs `s3:PutObject` and `s3:DeleteObject` on
`<bucket>/sanvio-well-architected/*` (and `s3:DeleteObjectVersion` if the bucket
keeps versions), and `wellarchitected:GetAgentProfile`,
`StartAgentRecommendationGeneration`, `GetAgentRecommendationGeneration`,
`ListAgentRecommendations` and `GetAgentRecommendation`. AWS's pages don't say which
of its own roles reads the upload: if the review can't open it, that's the first
thing to check.

**This part hasn't been run against a real AWS account yet.** It's written from
AWS's documentation and tested against a stand-in.

## Commands

In a factory from before 2027.01, type `python3 scripts/well_architected.py` in place
of `./factory well-architected`.

| Command | Does |
|---|---|
| `start <name> --project <folder>` | Begins a review, or says where it left off. `--pillars security,reliability` covers only those |
| `questions <name> [pillar]` | The questions, with links to AWS's pages |
| `answer <name> <ID> meets\|partly\|doesnt\|unknown` | Saves an answer, with `--at <file>:<line>` or `--person <role>` |
| `status <name>` | What's answered, by pillar, and what's next |
| `aws <name>` | AWS's own review, after a yes |
| `report <name>` | Writes `report.md` |
| `check <name>` | Exits 1 until it all holds up |

The questions are named by AWS's own IDs, as they were on 2026-11-16, with a few
words of ours on what each is about.
