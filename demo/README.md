# Demo UI

A local page that shows one Always-On Ops run: the 5 agents, each step's result, the
compliance verdict, and the resolution record. It reads `traces/` and `resolutions/`.

## Run it

```bash
node demo/server.mjs          # then open http://localhost:4173
```

Needs Node 18+ and nothing to install. It listens on `127.0.0.1` only.

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `4173` | port |
| `REPO_ROOT` | the repo root | folder holding `traces/` and `resolutions/` (and where runs are started) |

## Start a run from the page

The **Lancer un run** button starts `claude -p ... --agent ops-orchestrator` in `REPO_ROOT`
(one run at a time; it needs the `claude` CLI logged in). A run takes a few minutes and bills
normal usage. The orchestrator picks the highest-ranked open ticket that has no
`resolutions/<ticket>.md` yet; type a `PROD-xxxx` id to force one.

The Resolution Logger **edits `runbooks/`** when an incident exposes a gap. To keep your
working tree clean, demo on a throwaway copy:

```bash
git worktree add ../joker-demo HEAD
REPO_ROOT=../joker-demo node demo/server.mjs
```

To replay from scratch, delete the copy's `traces/` and `resolutions/` folders.

## Same thing without the page

```bash
claude --agent ops-orchestrator      # interactive; the orchestrator must be the main thread
```

## What you see

- the pipeline strip (classifier, diagnostician, engineer, compliance reviewer, logger)
- status, ticket, priority/severity and the number of engineer/reviewer attempts
- one expandable row per call, with the verdict, violations and required changes, and the raw JSON
- the written resolution record
