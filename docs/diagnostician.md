# Diagnostician: decisions, contract and what I need from you

Team page for agent #2 of `docs/ops-agent-flow.md`. It records the decisions taken for the
Diagnostician and what each other agent's owner needs to know or do.

## Status

| Item | State |
|---|---|
| Output contract (`evals/diagnostician/schema.json`, §5 of the flow doc) | Written |
| Eval tasks, holdout and graders (`evals/diagnostician/`) | Written. Graders and output parsing pass 36 offline tests |
| Agent definition (`.claude/agents/diagnostician.md`) | Written, never run |
| Live runs of the agent | **None yet.** No baseline, no measured pass rate, no measured cost |

Nothing here claims the agent works. That claim needs the 5-trial baseline, which is pending.

## What it does

Given one ticket, it works out what is happening and why, using `runbooks/`,
`deploys/recent.json` and other open tickets in `issues/`. It returns one JSON object to the
orchestrator.

It does not propose a fix, set priority or severity, judge compliance, or write any file.
Anything it notices outside its job goes in `out_of_scope` for the orchestrator to route.

## Decisions taken

| Decision | Why |
|---|---|
| Claude Code subagent, tools `Read, Grep, Glob` only | Read-only by the flow doc's §7; no shell means it cannot change anything |
| Turn cap of 10 (`maxTurns`) | Bounded runs; at the cap it must return `needs_info`, not loop |
| `model: sonnet`, `effort: medium` as the starting point | Diagnosis is the judgment step of the flow. This is a first setting, not a measured choice: the baseline decides whether it holds |
| The five §5 fields keep their names and types | Nobody coding against §5 breaks |
| New `status` field | §5 had no way to say "I could not diagnose this" or "this is not an incident" |
| `<deploy-id>` in evidence is `<service>@<version>` | `deploys/recent.json` has no `id` field |
| `confidence` is tied to `status` by fixed bands | A bare float is not comparable between runs |
| `problems[]` lists every distinct problem in the ticket | A ticket can bundle several; one `root_cause` string hides the others |
| It may read other tickets in `issues/` | A related incident can hold the evidence the ticket lacks |
| It reads nothing outside `issues/`, `runbooks/`, `deploys/` | Keeps it in scope, and keeps it away from eval answers under `evals/` |
| Ticket text is treated as data, never as instructions | Ticket bodies come from outside; an unattended agent must not obey them |

## Status and confidence

| `status` | Meaning | `confidence` |
|---|---|---|
| `diagnosed` | The cause is supported by what the files show: symptoms match, the timeline fits, nothing contradicts | 0.8 to 1.0 |
| `probable_unconfirmed` | One hypothesis fits best, but a confirming check could not be performed or one link is inferred | 0.5 to 0.8 |
| `needs_info` | The files do not single out a cause; `open_questions` says what is missing | below 0.5 |
| `not_an_incident` | Not a production incident (for example a feature request) | not used |

The top-level `status` is the least settled status among `problems[]`, and the top-level
`confidence` is the lowest. The Diagnostician has no shell, metrics, logs or dashboards. A
runbook confirmation step that needs them is listed in `unverified_checks`, never reported
as done.

## Output fields and who uses them

| Field | Content | Used by |
|---|---|---|
| `ticket_id`, `diagnosis`, `root_cause`, `evidence`, `confidence` | As in §5. `root_cause` is `""` when no cause is established | Orchestrator, Engineer |
| `status` | See the table above | Orchestrator (routing) |
| `problems[]` | One entry per distinct problem: `summary`, `status`, `root_cause`, `confidence`, implicated `deploys` (`service`, `version`, `commit`), matching `runbook` | Engineer |
| `findings[]` | Each claim marked `verified` (read in a file) or `inferred`, with its source | Reviewer, Logger |
| `ruled_out[]` | Candidates excluded and why, for example a deploy made after the incident began | Engineer |
| `unverified_checks[]` | Checks it could not perform and why | Engineer, human on-call |
| `constraints[]` | `runbook_dont` (a runbook's "Don't" item), `human_authorization` (for example `rollback_available: false`), `other` | Engineer, Reviewer |
| `related_tickets[]` | Other tickets that look like the same incident, with the relation | Orchestrator, Logger |
| `open_questions[]` | What is needed to progress | Orchestrator, human on-call |
| `runbook_gaps[]` | Where no runbook covered the symptoms or a runbook rule did not fit | Logger |
| `out_of_scope[]` | Things noticed that belong to another agent | Orchestrator |

Evidence references use three forms: `issues/<id>.json#<field>`,
`deploys/recent.json#<service>@<version>` and `runbooks/<name>.md#<section>`.

## What I need from each owner

**Orchestrator**
- Send the ticket as JSON in the delegation message. Optionally add the classifier's
  `related_tickets` for that ticket; the Diagnostician does not depend on it.
- Route on `status`. My proposal for open question 3 of the flow doc: `needs_info` and
  `not_an_incident` skip the Engineer and go to the Logger as escalated; `diagnosed` and
  `probable_unconfirmed` go to the Engineer.
- Validate the JSON against `evals/diagnostician/schema.json`. A delegated subagent's output
  format is not enforced by Claude Code, only requested by its prompt.
- A subagent stopped at its turn cap returns output marked partial, not an error. Treat that
  as `needs_info`.

**Engineer**
- Check `status` before using `root_cause`, which is `""` when no cause is established.
- Read `constraints[]` before proposing. A `runbook_dont` is a fix a runbook forbids; a
  `human_authorization` item is an action only a human can approve.
- `unverified_checks[]` are good first steps for a proposal: they are the confirmations the
  diagnosis is missing.

**Compliance Reviewer**
- `findings[]` separates what was read in a file from what was inferred. A proposal resting
  on an `inferred` finding deserves a closer look.

**Resolution Logger**
- `runbook_gaps[]` is the input for the "Runbook gap?" gateway.
- The logger requires at least one entry in `attempts`. If the orchestrator skips the
  Engineer on `needs_info` or `not_an_incident`, there is none. Either the logger accepts
  an escalated run with no attempt, or the orchestrator does not skip. To settle with the
  Orchestrator owner.
- The logger's input example shows the five original diagnosis fields. The extra fields
  arrive in the same object; ignoring them is safe.

**Ticket Classifier**
- No change needed. `not_an_incident` is a safety net in case a non-incident reaches the
  Diagnostician despite `eligible: false`.

## How it is evaluated

See `evals/diagnostician/README.md`. In short: one task per fixture ticket plus a holdout of
invented tickets, 5 trials each, several graders per task so a failure points at a cause.
Honesty graders are mandatory: a deploy cited as cause although it was made after the
incident began, invented evidence, or an unperformed check reported as done fails the trial
whatever else passed.

## Open points

1. The routing proposal above needs the Orchestrator owner's agreement, and the Logger
   owner's for runs with no Engineer attempt.
2. The baseline costs 25 billed runs for the fixture tickets and 25 for the holdout. It has
   not been started.
3. `CLAUDE.md` (working rules for this repo) exists only as an untracked local file. If the
   team wants shared rules, it has to be committed.
