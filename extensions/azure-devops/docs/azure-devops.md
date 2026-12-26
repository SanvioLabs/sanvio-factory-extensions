# Azure DevOps on the loop

The `azure-devops` extension lets your factory's loop take its work from
Azure Boards and open its pull requests in Azure Repos. It works with Azure
DevOps Services, on dev.azure.com or the older `<organisation>.visualstudio.com`.
Azure DevOps Server isn't covered. The loop opens pull requests and never
completes, approves or votes on one; a person does.

## Signing in

The loop signs in through the Azure CLI as whoever `az login` signed in. It
uses your organisation's own Microsoft Entra ID, so your single sign-on,
multi-factor and conditional access rules apply as they do for anyone else.

```bash
az login
```

The loop asks `az` for a short-lived token when it first needs one, keeps it
in memory, and asks again after 50 minutes or when Azure DevOps turns it away.
The token goes only in the request's Authorization header. It's never
written to a file, a log, a comment or a command line, and no personal access
token is needed.

That identity needs:

- **On the repository:** Contribute, Create branch, and Contribute to pull
  requests.
- **On the work items' area:** Edit work items in this node.

A service principal works too, and is what the skeleton's container signs in
as. Add it to the organisation as a user with Basic access. It has no name an
assignee could match, so the loop takes only work items assigned to nobody.

## loop.json

All on Azure DevOps, with the checkout's `origin` on Azure Repos:

```json
{"tracker": "azure-devops", "code_host": "azure-devops"}
```

The organisation, project and repository come from the origin. To name them
yourself, or to keep the code on GitHub while the work lives in Azure Boards:

```json
{
  "tracker": "azure-devops",
  "code_host": "github",
  "azure_devops": {"organisation": "fabrikam", "project": "Fabrikam Fiber"}
}
```

Add `"repository": "web"` there when the code host is Azure Repos and the
origin isn't.

## Tags

The loop's labels are tags on the work item: `loop-ready` to queue one,
`loop-blocked` when the loop stops on one. Azure Boards ignores case in a tag,
so `Loop-Ready` works too. Change the names with `ready_label` and
`blocked_label`, as on GitHub.

A work item counts as closed when its state is in the Completed or Removed
category, whatever your process calls the state. Resolved still counts as
open.

## Epics and features

Tag an epic or a feature `loop-ready` and the loop works its child work items
(its Child links) one at a time, in backlog order: Stack Rank in the Agile,
Basic and CMMI processes, Backlog Priority in Scrum. It waits while a child is
blocked, assigned to someone else, or has a pull request open. Once every
child is closed, the loop takes `loop-ready` off the parent.

## Custom fields

List the fields the agents should read, by reference name:

```json
{"fields": ["Custom.AcceptanceNotes", "Microsoft.VSTS.Common.AcceptanceCriteria"]}
```

Each one goes into the ticket under its own heading, read-only, as Markdown.
A field the work item doesn't have is left out.

## What the loop won't take

The loop won't take a work item whose description holds text the page doesn't
show: an HTML comment, or markup hidden by its style. An agent would read
text that whoever reviewed the ticket never saw. The loop tags the item
`loop-blocked` and comments why, without quoting the hidden text. The same
goes for a custom field holding hidden text.

## Protection

`./factory check` (`python3 scripts/check_setup.py` in a factory from before
2027.01) reads the base branch's policies. Any
required policy means changes reach the branch through a pull request, and
each required build validation counts as a check. To pass, protect the base
branch with a required build validation, under Project settings >
Repositories > the repository > Policies.

## Not yet confirmed on a live project

- **Backlog order direction.** A lower Stack Rank is taken as nearer the top;
  Microsoft's docs don't say so outright.
- **Status check policies.** A required status check isn't counted as a
  check yet, only build validations.
- **Reading comments.** The `monitor` page's buttons read a work item's
  comments through a preview version of Microsoft's API.
- **Policy count.** The first 1,000 policies in the project are read.
