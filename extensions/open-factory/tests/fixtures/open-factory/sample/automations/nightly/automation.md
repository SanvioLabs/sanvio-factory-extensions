---
displayName: Nightly check
worker: planner
secrets:
  - NIGHTLY_KEY
triggers:
  - provider: schedule
    event: cron_fired
    schedule:
      cron: "0 6 * * *"
---
Look for broken links in the shop.
