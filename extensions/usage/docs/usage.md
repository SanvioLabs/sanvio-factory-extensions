# What your agents used

The `usage` extension shows the tokens each of the loop's agent sessions used and about what it
cost, whichever agent did the work. Codex reports tokens and no dollars, so
without this its cost can't be seen.

The loop keeps a record of every plan, build and review from version 2027.02 of
the factory on. This reads those records, for the factory and all its projects.
It opens no connection, and the records hold no prompt or reply.

## See it

| Command | Shows |
|---|---|
| `./factory usage` | The last 30 days, by agent and model, with a total |
| `./factory usage --issue 12` | Each session of one issue. Add `--repo you/app` if two repos have a #12 |
| `./factory usage --by step` | The same, added up by `who`, `step`, `agent`, `model`, `repo`, `day` or `issue` |
| `./factory usage --days 90` | Further back. The loop keeps 90 days unless you set `SANVIO_KEEP_DAYS` |
| `./factory usage --compare` | The same tokens at every model's prices |
| `./factory usage --csv usage.csv` | Every line behind the report, for a spreadsheet |
| `./factory usage prices` | How old the price list is, and which of your models it lacks |

## Count your own sessions

A session you hold with Claude Code or Codex yourself isn't in the loop's records.
To count those too:

```bash
./factory usage sessions on     # from now on, in this clone only
./factory usage                 # yours and the loop's apart, then one total
./factory usage --who me        # only yours, or --who loop
./factory usage sessions off
```

It reads the files those tools already keep on your machine, each time you ask for
a report. It counts sessions you started in this factory's folder or in a project
under it, and only what they used after you turned it on. It takes how many tokens,
which model, the session's ID, the folder, the time and how it was started, and
never what was said.

- The loop's own sessions are in those files too. They're left out, so nothing
  counts twice. So is any session nobody was sitting at, such as your own script
  that runs `claude -p` or `codex exec`.
- Neither tool promises its file format. If some of a file can't be read, the
  report says how many files that was.
- Claude Code names a session's folder after where it started. If a folder beside
  your factory has a name that starts the same, such as `factory-old`, its files are
  opened only as far as the line that says where the session began.
- Your own sessions have no issue, step or repo, and Claude Code's files give no
  dollars, so their cost is always an estimate.
- No other agent's own sessions are read.

## Read the cost

- **Reported** is what the agent said it spent. Claude Code does.
- **Estimated** is the tokens at the provider's standard API price. On a
  subscription, use within your plan isn't billed by the token, so an estimate says
  what the same work would cost at API prices, not what you'll pay.
- **Unknown** means the agent didn't say what it used, or its model isn't in the
  price list. It's counted beside the total and never added in as $0.

An estimate can be off in these ways:

- **Long prompts.** Some models charge more above a certain length. The list has
  the standard price, so a session that went over it is estimated low.
- **Claude's cache.** Text kept for an hour costs more than text kept for five
  minutes. A record from Claude Code that doesn't say which is taken as an hour,
  so it can be a little high. This matters only where Claude gave no dollars, and in
  `--compare`.
- **Discounts and other prices.** Batch and priority prices, cloud providers'
  own prices and your own agreements aren't in it.

`--compare` is a guide and not a forecast. Another model would use a different
number of tokens for the same work, and might need more rounds.

## Have the budget count it

`max_issue_cost_usd` in `loop.json` stops an issue that has spent too much. It
can't see an agent that reports no dollars, unless you add one line:

```json
{"max_issue_cost_usd": 5, "cost": "usage"}
```

The loop then adds the estimate for each such session, and says the total is
estimated. It's checked before each agent starts, so an issue can go over by one
session. A session whose cost is unknown isn't counted, and the log says so once an
issue. `"stop_on_unknown_cost": true` blocks the issue instead.

## Prices

`scripts/usage_prices.json` holds each model's prices, the day they were checked
and where they came from. A model is in it only when two published lists agree.
After 60 days the report warns you, and `./factory update usage` brings a newer list
when there is one.

To add a model or correct a price, put it in the factory's `loop.json`, in dollars
for a million tokens. `cache_read` and `cache_write` are optional. Without them,
cached tokens cost the same as `input`:

```json
{"usage": {"prices": {"my-model": {"input": 1.0, "cache_read": 0.1, "output": 5.0}}}}
```
