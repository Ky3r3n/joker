# Always-On Ops Agent: Multi-Agent Resolution Flow

How the team will solve the exercise: one **orchestrator** runs five specialised **subagents**. Together they take the most relevant open incident from start to finish: triage, diagnosis, fix, compliance review and write-up. Every step is logged and traced.

---

## 1. Overview

| Input in the repo         | Used by                                |
| ------------------------- | -------------------------------------- |
| `issues/*.json`           | Classifier, every later step (the ticket) |
| `compliance-policy.md`    | Classifier, Reviewer                   |
| `contracts/*.md`          | Classifier (vendor exposure only: these are vendor contracts, not customer SLAs), Reviewer |
| `runbooks/*.md`           | Diagnostician, Logger (update/create)  |
| `deploys/recent.json`     | Diagnostician (deploy correlation)     |

**Principle:** the orchestrator only coordinates. It never diagnoses or fixes anything itself. Each subagent has a single job, a narrow set of inputs and a defined output.

---

## 2. Agents & responsibilities

| # | Agent | Responsibility | Reads | Returns / writes |
|---|-------|----------------|-------|------------------|
| 0 | **Orchestrator** | Drives the flow, holds run state and the review-loop counter, routes messages between subagents, writes traces | Subagent outputs | Trace events, final run status |
| 1 | **Ticket Classifier** | Assigns **priority** and **severity** to every open ticket and ranks them so the orchestrator can pick the most relevant one | `issues/`, `compliance-policy.md`, `contracts/` | Ranked list with priority, severity and justification |
| 2 | **Diagnostician** | Works out what is happening (**diagnosis**) and why (**root cause**), e.g. by correlating with recent deploys | Ticket, `runbooks/`, `deploys/recent.json` | Diagnosis, root cause, evidence, confidence |
| 3 | **Engineer** | Proposes a concrete fix. On a retry it addresses the reviewer's objections | Ticket, diagnosis, previous reviewer feedback | Proposed solution (steps, rollback, risk) |
| 4 | **Compliance Reviewer** | Checks the proposed fix against compliance policy and contract terms, then decides whether it is compliant | Ticket, proposal, `compliance-policy.md`, `contracts/` | `approved` / `rejected` + violated clauses + required changes |
| 5 | **Resolution Logger** | Writes the resolution record. Updates an existing runbook, or adds a new one, if the incident exposed a gap | Full run context | `resolutions/<ticket>.md`, `runbooks/*.md` changes |

---

## 3. Process flow (BPMN-style)

Legend: circles are start/end events, rectangles are tasks, diamonds are gateways (decisions), and each lane is one agent. Dotted lines go to the trace store.

```mermaid
flowchart TD
    START(("Start"))
    PICK["Orchestrator<br/>pick next most relevant ticket"]
    INIT["Orchestrator<br/>open run (run_id), attempt = 0"]
    INC["Orchestrator<br/>attempt = attempt + 1"]
    GW1{"Reviewer:<br/>compliant?"}
    GW2{"Attempts<br/>left? (max 3)"}
    FEED["Orchestrator<br/>forward reviewer objections to Engineer"]
    ESC["Orchestrator<br/>mark UNRESOLVED / escalate to human"]
    END_OK(("End"))

    subgraph L1["Ticket Classifier"]
        CLS["Score open tickets<br/>priority + severity<br/>(compliance + contracts)"]
    end

    subgraph L2["Diagnostician"]
        DIAG["Diagnose + root cause<br/>(runbooks + deploys)"]
    end

    subgraph L3["Engineer"]
        ENG["Propose fix"]
    end

    subgraph L4["Compliance Reviewer"]
        REV["Check fix vs<br/>compliance + contracts"]
    end

    subgraph L5["Resolution Logger"]
        LOG["Write resolution record"]
        RB{"Runbook gap?"}
        RBU["Update / add runbook"]
    end

    TRACE[("Trace store<br/>traces/run_id/")]

    START --> CLS --> PICK --> INIT --> DIAG --> INC --> ENG --> REV --> GW1
    GW1 -- "yes" --> LOG
    GW1 -- "no" --> GW2
    GW2 -- "yes" --> FEED --> INC
    GW2 -- "no" --> ESC --> LOG
    LOG --> RB
    RB -- "yes" --> RBU --> END_OK
    RB -- "no" --> END_OK

    CLS -.-> TRACE
    DIAG -.-> TRACE
    ENG -.-> TRACE
    REV -.-> TRACE
    LOG -.-> TRACE
    RBU -.-> TRACE

    classDef event fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px;
    classDef task fill:#e3f2fd,stroke:#1565c0;
    classDef orch fill:#fff8e1,stroke:#f9a825;
    classDef gateway fill:#fce4ec,stroke:#ad1457;
    classDef store fill:#eeeeee,stroke:#616161,stroke-dasharray:3 3;
    classDef esc fill:#ffebee,stroke:#c62828;

    class START,END_OK event;
    class CLS,DIAG,ENG,REV,LOG,RBU task;
    class PICK,INIT,INC,FEED orch;
    class GW1,GW2,RB gateway;
    class TRACE store;
    class ESC esc;
```

### Step by step

1. **Classify.** The orchestrator asks the Ticket Classifier to score every open ticket in `issues/`. Priority and severity take into account the compliance policy (e.g. data or security exposure) and the contracts (customer tier, SLA and penalty terms). The orchestrator picks the highest-ranked ticket.
2. **Diagnose.** The orchestrator sends the ticket to the Diagnostician and **waits** for the diagnosis and root cause. The Diagnostician uses the runbooks and correlates the incident with `deploys/recent.json`.
3. **Propose.** The orchestrator sends the ticket and diagnosis to the Engineer, who returns a proposed solution.
4. **Review.** The orchestrator sends the ticket and the proposal to the Compliance Reviewer.
   - **Approved:** go to step 5.
   - **Rejected:** the orchestrator forwards the reviewer's objections to the Engineer (back to step 3).
   - The loop runs **at most 3 times**. If the third proposal is still rejected, the ticket is marked *unresolved / escalated*.
5. **Log.** In both cases (resolved or escalated) the orchestrator sends the full context to the Resolution Logger. The logger writes the resolution and updates an existing runbook or adds a new one when needed.

---

## 4. Sequence view (for implementers)

```mermaid
sequenceDiagram
    autonumber
    participant O as Orchestrator
    participant C as Ticket Classifier
    participant D as Diagnostician
    participant E as Engineer
    participant R as Compliance Reviewer
    participant L as Resolution Logger
    participant T as Trace store

    O->>C: classify(open tickets)
    C-->>O: ranked list (priority, severity, rationale)
    O->>T: trace(classify)
    Note over O: pick top ticket, open run_id

    O->>D: diagnose(ticket)
    D-->>O: diagnosis + root cause + evidence
    O->>T: trace(diagnose)

    loop attempt 1..3 (until approved)
        O->>E: propose_fix(ticket, diagnosis, feedback?)
        E-->>O: proposal
        O->>T: trace(propose, attempt n)
        O->>R: review(ticket, proposal)
        R-->>O: verdict (approved | rejected + objections)
        O->>T: trace(review, attempt n)
    end

    alt approved
        O->>L: log(ticket, diagnosis, approved proposal, review history)
    else 3 rejections
        O->>L: log(ticket, diagnosis, last proposal, objections, status=ESCALATED)
    end
    L-->>O: resolution record + runbook changes
    O->>T: trace(log), close run
```

---

## 5. Hand-off contracts

Every step passes structured JSON, so a subagent can be swapped or tested on its own.

```jsonc
// Classifier → Orchestrator
// Scales: priority P1–P4 (urgency), severity SEV1–SEV4 (technical impact).
// Non-incidents (features) are ranked but eligible=false, SEV4/P4.
{ "ranked": [ { "rank": 1, "ticket_id": "PROD-XXXX", "type": "incident|feature|other",
                "eligible": true, "priority": "P1", "severity": "SEV2",
                "signals": ["..."], "rationale": "...",
                "sources": ["issues/PROD-XXXX.json"],
                "policy_refs": ["compliance-policy.md#..."],
                "contract_refs": ["contracts/<vendor>.md#..."],
                "related_tickets": ["PROD-YYYY"] } ],
  "recommended_ticket_id": "PROD-XXXX" }

// Orchestrator → Diagnostician
{ "run_id": "...", "ticket_id": "...", "ticket_file": "issues/PROD-XXXX.json",
  "classification": { /* classifier's ranked entry for this ticket */ } }

// Diagnostician → Orchestrator
// Full schema: evals/diagnostician/schema.json. Field guide: docs/diagnostician.md.
// The five original fields keep their names and types. <deploy-id> is <service>@<version>.
// status: diagnosed (confidence >= 0.8) | probable_unconfirmed (0.5–0.8) | needs_info (< 0.5)
//         | not_an_incident. root_cause is "" when no cause is established.
// A subagent stopped at its turn cap returns partial output: treat that as needs_info.
{ "ticket_id": "PROD-XXXX", "status": "diagnosed|probable_unconfirmed|needs_info|not_an_incident",
  "diagnosis": "...", "root_cause": "...",
  "evidence": ["issues/PROD-XXXX.json#body", "deploys/recent.json#<service>@<version>",
               "runbooks/<name>.md#<section>"],
  "confidence": 0.0,
  "problems": [ { "summary": "...", "status": "...", "root_cause": "...", "confidence": 0.0,
                  "deploys": [ { "service": "...", "version": "...", "commit": "..." } ],
                  "runbook": "runbooks/<name>.md" } ],
  "findings": [ { "claim": "...", "kind": "verified|inferred", "source": "..." } ],
  "ruled_out": [ { "candidate": "...", "reason": "..." } ],
  "unverified_checks": [ { "check": "...", "reason": "..." } ],
  "constraints": [ { "type": "runbook_dont|human_authorization|other", "detail": "...", "source": "..." } ],
  "related_tickets": [ { "ticket_id": "PROD-YYYY", "relation": "..." } ],
  "open_questions": ["..."], "runbook_gaps": ["..."], "out_of_scope": ["..."] }

// Orchestrator → Engineer
// feedback is null on attempt 1; on retries it is the previous attempt, unchanged.
{ "run_id": "...", "ticket_id": "...", "ticket_file": "issues/PROD-XXXX.json",
  "attempt": 1, "classification": { }, "diagnosis": { /* Diagnostician output */ },
  "feedback": null | { "previous_proposal": { /* Engineer output */ },
                       "review": { /* Reviewer output */ } } }

// Engineer → Orchestrator
{ "ticket_id": "...", "attempt": 1, "proposal": "...", "steps": ["..."],
  "rollback": "...", "risk": "low|medium|high", "addresses_objections": ["..."] }

// Orchestrator → Reviewer
{ "run_id": "...", "ticket_id": "...", "ticket_file": "issues/PROD-XXXX.json",
  "attempt": 1, "classification": { }, "proposal": { /* Engineer output */ } }

// Reviewer → Orchestrator
{ "ticket_id": "...", "attempt": 1, "verdict": "approved|rejected",
  "violations": [ { "source": "compliance-policy.md#...", "reason": "..." } ],
  "required_changes": ["..."] }

// Orchestrator → Logger (full run context)
{ "run_id": "...", "ticket_id": "...", "status": "RESOLVED|ESCALATED",
  "classification": { /* classifier's ranked entry for this ticket */ },
  "diagnosis": { /* Diagnostician output */ },
  "attempts": [ { "attempt": 1, "proposal": { /* Engineer output */ },
                  "review": { /* Reviewer output */ } } ],
  "final_proposal_attempt": 1 }

// Logger → Orchestrator
// On invalid input the logger writes nothing and returns { "ticket_id": ..., "error": "..." }.
{ "ticket_id": "...", "status": "RESOLVED|ESCALATED",
  "resolution_file": "resolutions/PROD-4487.md",
  "runbooks_changed": [ { "file": "runbooks/...", "change": "updated|created",
                          "reason": "..." } ] }
```

---

## 6. Logging & tracing

**Everything is logged.** The orchestrator emits a trace event for every subagent call, both request and response.

Trace event fields:

| Field | Description |
|-------|-------------|
| `run_id` | One per ticket processed |
| `ticket_id` | e.g. `PROD-4487` |
| `seq` | Event counter within the run |
| `step` | `classify` / `diagnose` / `propose` / `review` / `log` / `close` |
| `agent` | Subagent name |
| `attempt` | Review-loop iteration (1–3), where applicable |
| `input` / `output` | Full payloads (or references to files) |
| `status` | Call outcome: `ok` / `invalid_output` / `error` |
| `verdict` / `run_status` | Reviewer verdict; `RESOLVED` / `ESCALATED` / `NO_ELIGIBLE_TICKET` / `FAILED` on `log` and `close` |
| `started_at`, `duration_ms` | Timing |
| `tokens`, `model` | Cost/usage (optional) |

Suggested storage layout:

```
traces/
  <run_id>/
    events.jsonl            # append-only, one line per event
    01-classifier.json
    02-diagnostician.json
    03-engineer-a1.json
    04-reviewer-a1.json
    05-engineer-a2.json     # only if a retry was needed
    ...
    99-logger.json
resolutions/
  <ticket_id>.md            # human-readable resolution / escalation report
```

---

## 7. Rules & guardrails

- **Max 3 engineer↔reviewer loops.** After that the ticket is escalated, never silently dropped.
- The reviewer's objections are passed to the Engineer **verbatim**.
- The orchestrator **waits** for each subagent before moving on (sequential hand-offs).
- All subagents are **read-only** except the Resolution Logger, which is the only one that writes `resolutions/` and `runbooks/`.
- Escalated tickets are still logged, with the last proposal and the outstanding objections.
- Every subagent cites its sources (ticket, runbook, deploy, contract and policy sections) so decisions are auditable.

---

## 8. Open questions for the team

1. One ticket per run, or keep looping until the queue is empty? **Decided:** one ticket per run. The orchestrator takes the highest-ranked eligible ticket that has no `resolutions/<ticket_id>.md` yet, so each scheduled run moves on to the next one. Escalated tickets keep their record and wait for a human.
2. Should a human approve the fix before it is applied, or does reviewer approval suffice for the exercise? **Decided for now:** reviewer approval suffices; no agent applies anything, the fix is only recorded.
3. Should a low-confidence diagnosis also trigger escalation, before the engineer is involved? *Still open.* For now the confidence is passed on and recorded, and the run continues.
4. Where do traces live: committed to the repo, or in an external store? **Decided:** in the repo, under `traces/<run_id>/`.

---

## 9. Running it

The orchestrator is `.claude/agents/ops-orchestrator.md`. It must be the main thread, because subagents cannot start other subagents:

```bash
claude --agent ops-orchestrator "Run the ops resolution flow."
claude --agent ops-orchestrator "Run the ops resolution flow for PROD-4498."   # force a ticket
```

Subagent types it calls: `ticket-classifier`, `diagnostician`, `engineer`, `compliance-reviewer`, `resolution-logger`. A missing one ends the run as `FAILED` at that step, with the trace written so far.
