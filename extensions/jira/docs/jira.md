# Jira on the loop

The `jira` extension lets your factory's loop take its work from a Jira Cloud
project and open its pull requests on GitHub. The loop reads a ticket, changes
its own two labels and comments. It never moves a ticket to another status,
edits its text, or creates or deletes one. A person merges.

It needs a factory on 2027.01 or later. An older loop writes `Closes #3` in the
pull request for SHOP-3, and merging it would close GitHub's own issue 3, so the
extension refuses to run there.

## Signing in

The loop signs in with an Atlassian API token. Use a service account of its
own, so its comments carry its name and it sees only the projects it's given.
A person's account works too.

1. In Atlassian Administration, go to **Directory > Service accounts**, create
   one, and give it access to Jira. In the Jira project, let it browse the
   project, edit issues and add comments.
2. Create an API token for it with the scopes `read:jira-work`,
   `write:jira-work` and `read:jira-user`. A token lasts a year at most, so put
   its end date in your calendar.
3. Keep the token in your password manager or your system's keychain. For a
   Mac's keychain, run these two lines one at a time. Copy the token once the
   first is waiting, paste it and press Return; nothing shows:

   ```bash
   read -rs JIRA_TOKEN
   printf 'add-generic-password -U -s jira-loop -a %s -w %s\n' "$USER" "$JIRA_TOKEN" | security -i; unset JIRA_TOKEN
   ```

   Don't type it at the prompt `security` gives by itself. That keeps 128
   characters, says nothing, and Jira then refuses the token with `HTTP 401`.
4. In your own terminal, so the token never goes into a conversation with an
   agent, pipe it to each command that reaches Jira, with the account's email set
   for that command alone:

   ```bash
   jira() { security find-generic-password -s jira-loop -w | JIRA_EMAIL="the account's email" "$@"; }

   jira ./factory check
   jira ./factory run
   ```

   With another password manager, or in a pipeline, use the command that prints
   the secret in place of `security`. Without the pipe it asks for the token, and
   nothing shows as you type. On Windows it doesn't ask, so pipe it.

Never put the token in `loop.json`, or in any file in the repo. The loop refuses
one in its environment, as `JIRA_API_TOKEN`: other programs running as you can
read a process's environment.

The loop takes the sign-in off its environment and its input before it starts
anything, so your agents, tests and hooks aren't given the token. That isn't a
wall. An agent runs as the same user as the loop, so it could read what that
user can, including your keychain. If you need a wall, run the agents as another
user or on another machine.

The start buttons in `monitor` and `voice` can't pass a token on, so on Jira
they say the loop couldn't sign in. Start it with the command above.

`review-replies` works by hand on Jira, not as the loop's hook, since the loop
gives its sign-in to nothing it starts. In `strict` mode a piped command can't
also ask you for a yes, so leave out the pipe and type the token when it asks:
`JIRA_EMAIL="the account's email" ./factory replies run`.

It's held in memory and goes only to `api.atlassian.com`, in a header. It's never
written to a file, a log, a comment or a command line.

## loop.json

```json
{
  "tracker": "jira",
  "code_host": "github",
  "jira": {"cloud_id": "11111111-2222-3333-4444-555555555555", "project": "SHOP"}
}
```

- **`cloud_id`:** your site's ID. Open
  `https://<your site>.atlassian.net/_edge/tenant_info` to see it.
- **`project`:** the letters before the number in a ticket's key, in capitals.

One factory works one Jira project. The loop goes by the number, so SHOP-123 is
issue 123 in its log, its folders and its branch, `loop/issue-123`. The pull
request's title starts with the whole key, so Jira's GitHub app can link it.

If that Jira project holds tickets for several repos, use the `projects`
extension and give each repo a ready label of its own. Its `docs/projects.md`,
*Several repos on one Jira or Azure Boards project*, has how. An epic's children
are all built in the repo the epic was labelled for.

Then run `./factory check` with the token piped in, as above. It says so if the token doesn't work, the project
can't be seen, or the account can't edit or comment.

## Labels

Put the label `loop-ready` on a ticket to queue it. The loop takes the label
off when it opens the pull request. When it stops on a ticket it swaps the
label for `loop-blocked` and comments why. Change the names with `ready_label`
and `blocked_label`. A Jira label can't have a space.

A ticket assigned to someone else is left alone. The loop takes one assigned to
its own account, or to nobody.

## Epics and subtasks

Label an epic `loop-ready` and the loop works its child tickets one at a time,
in backlog order. A ticket with subtasks is worked the same way, subtask by
subtask. It waits while a child is blocked, assigned to someone else, or has a
pull request open.

- **Someone has to finish each child.** A child counts as finished when its
  status is in Jira's *Done* category, whatever your team calls the status.
  The loop never changes a status, so move the ticket when its pull request
  merges, or have a Jira automation do it. Until then the epic waits.
- **An epic with no children isn't built.** The loop logs that and waits.
- **Every child has to be in the same Jira project.** One in another project
  stops the epic, and the log names it.

"Is blocked by" links aren't read. If one ticket has to wait for another, put
`loop-ready` on it when it can start.

## What the agents read

The description, as Markdown: headings, lists, checkboxes, tables, code, links
and panels keep their shape. What can't be shown, such as an attachment or a
macro, leaves a line in brackets saying so. Write what matters in words, since
an agent can't see a screenshot. Comments on the ticket aren't read.

To add fields, name them as Jira shows them, or by ID:

```json
{"fields": ["Acceptance Criteria", "customfield_10042"]}
```

Each goes into the ticket under its own heading, read-only. A name that no
field has, or that two have, blocks the ticket and says so.

The loop won't take a ticket whose description holds white text, which an agent
would read and a person wouldn't see. It labels the ticket `loop-blocked` and
comments why.

## In the skeleton's container

Its firewall blocks Jira until you add `"egress_allow": ["api.atlassian.com"]`
to `loop.json`. Pass the email with `-e JIRA_EMAIL`, and pipe the token to
`docker run -i`. This hasn't been tried yet.

## Not covered

- Jira Data Center and Atlassian Government Cloud.
- More than one Jira project in a factory.

## Not yet confirmed on a live site

On 2026-12-30 it worked one small ticket on a live Jira Cloud site: it signed in
through a pipe, took the ticket, opened the pull request, removed the label and
commented once. Everything else has only been tested against a stand-in. Try one
small ticket first, and watch these:

- **Backlog order.** Children are sorted by Jira's Rank field.
- **Finished tickets.** The Done category's key is taken to be `done`.
- **Just-changed tickets.** Jira's search can lag behind a change. The loop
  names the tickets it just changed, then reads each one again before it acts.
