---
description: Builds and reviews.
workerRole: implement
harness:
  type: codex
  model: gpt-5.3-codex
  reasoningLevel: high
  auth:
    source: secret
    secretName: MODEL_KEY
requiredRepos:
  - owner: acme-example
    name: warehouse
---
Write the change the way the rest of the shop is written.
