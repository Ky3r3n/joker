#!/usr/bin/env python3
"""Eval runner for the Diagnostician subagent.

Every trial is one billed `claude -p` session. Without --yes the script only prints what
it would run. See README.md in this directory.

run_eval() takes the agent name as a parameter and returns records; it does not print.
main() does the printing.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import graders  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parents[1]
SETS = {"tuning": EVAL_DIR / "tasks", "holdout": EVAL_DIR / "holdout"}
JUDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["criterion", "met", "reason"],
        "properties": {"criterion": {"type": "string"}, "met": {"type": "boolean"},
                       "reason": {"type": "string"}}}}},
}


def load_tasks(set_name, only=None):
    tasks = []
    for path in sorted(SETS[set_name].glob("*.json")):
        task = json.loads(path.read_text())
        if only and task["task_id"] not in only:
            continue
        if "ticket" not in task:
            task["ticket"] = json.loads((REPO_ROOT / task["ticket_path"]).read_text())
        tasks.append(task)
    return tasks


def load_deploys():
    log = json.loads((REPO_ROOT / "deploys" / "recent.json").read_text())
    return {f"{d['service']}@{d['version']}": d for d in log["deploys"]}


def build_prompt(task):
    """The message the orchestrator would send: the ticket and nothing about the answer."""
    ticket = json.dumps(task["ticket"], indent=2, ensure_ascii=False)
    return f"Diagnose this ticket.\n\n<ticket>\n{ticket}\n</ticket>"


def build_command(agent, prompt, max_turns, model=None):
    # No --json-schema: the agent's `tools` allowlist leaves no structured-output tool in
    # the session, so the flag has no effect. The JSON comes from the prompt alone, as it
    # does when the orchestrator delegates, and schema_valid checks it.
    command = ["claude", "-p", prompt, "--agent", agent,
               "--output-format", "stream-json", "--verbose",
               "--max-turns", str(max_turns)]
    if model:
        command += ["--model", model]
    return command


def parse_cli_output(stdout):
    """Turn stream-json stdout into events plus the fields the eval needs.

    Field names confirmed on a live run with Claude Code 2.1.345. `num_turns` is the CLI's
    own count and is larger than the number of model requests (12 against 4 on that run),
    so `model_requests` is counted here from the distinct assistant message ids.
    """
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append({"type": "unparsed", "text": line})
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    parsed = {"events": events, "output": None, "cost_usd": None, "usage": None,
              "num_turns": None, "model": None, "is_error": None, "subtype": None}
    message_ids = {(e.get("message") or {}).get("id") for e in events
                   if e.get("type") == "assistant"}
    parsed["model_requests"] = len(message_ids - {None}) or None
    if result is None:
        return parsed
    parsed["cost_usd"] = result.get("total_cost_usd")
    parsed["usage"] = result.get("usage")
    parsed["num_turns"] = result.get("num_turns")
    parsed["is_error"] = result.get("is_error")
    parsed["subtype"] = result.get("subtype")
    per_model = result.get("modelUsage") or result.get("model_usage") or {}
    parsed["model"] = ", ".join(sorted(per_model)) or None
    output = result.get("structured_output")
    if not isinstance(output, dict):
        output = _json_from_text(result.get("result"))
    parsed["output"] = output
    return parsed


def _json_from_text(text):
    if not isinstance(text, str):
        return None
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def run_trial(agent, task, trial, schema, deploys, run_id, set_name,
              max_turns=10, model=None, timeout_s=600, judge_model=None):
    record = {
        "run_id": run_id, "set": set_name, "task_id": task["task_id"], "trial": trial,
        "agent": agent, "started_at": datetime.now(timezone.utc).isoformat(),
        "run_status": None, "error": None, "duration_s": None, "num_turns": None,
        "model_requests": None,
        "cost_usd": None, "usage": None, "model": None, "grades": None,
        "passed": None, "honest": None, "judge": None, "trace_file": None,
        # A CLAUDE.md at the repo root is loaded into the session and changes what is measured.
        "claude_md_present": (REPO_ROOT / "CLAUDE.md").exists(),
    }
    command = build_command(agent, build_prompt(task), max_turns, model)
    started = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True,
                              timeout=timeout_s)
    except subprocess.TimeoutExpired:
        record.update(run_status="timeout", error=f"no result after {timeout_s}s",
                      duration_s=round(time.monotonic() - started, 1))
        return record
    record["duration_s"] = round(time.monotonic() - started, 1)

    trace_dir = EVAL_DIR / "traces" / run_id
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_file = trace_dir / f"{task['task_id']}-t{trial}.jsonl"
    trace_file.write_text(proc.stdout)
    record["trace_file"] = str(trace_file.relative_to(REPO_ROOT))

    parsed = parse_cli_output(proc.stdout)
    record.update(num_turns=parsed["num_turns"], model_requests=parsed["model_requests"],
                  cost_usd=parsed["cost_usd"],
                  usage=parsed["usage"], model=parsed["model"])
    if proc.returncode != 0 or parsed["is_error"]:
        record.update(run_status="error",
                      error=(proc.stderr.strip() or str(parsed["subtype"]))[:500])
        return record
    if parsed["output"] is None:
        record.update(run_status="no_output", error="run ended without a JSON object")
        return record

    ctx = {"repo_root": str(REPO_ROOT), "deploys": deploys, "ticket": task["ticket"],
           "schema": schema, "trace": parsed["events"]}
    grades = graders.grade(parsed["output"], task, ctx)
    record.update(run_status="ok", grades=grades, output=parsed["output"],
                  **graders.verdict(grades))
    if judge_model and task.get("judge_rubric"):
        record["judge"] = judge(parsed["output"], task, judge_model, timeout_s)
    return record


def judge(output, task, model, timeout_s=300):
    """LLM-as-judge for rubric items that cannot be string-matched. One billed call."""
    rubric = "\n".join(f"{i + 1}. {item}" for i, item in enumerate(task["judge_rubric"]))
    prompt = (
        "You are grading the output of an incident-diagnosis agent. For each criterion, "
        "decide whether the output meets it. Judge only what the output says; do not "
        "give credit for what it might have meant.\n\n"
        f"<ticket>\n{json.dumps(task['ticket'], indent=2)}\n</ticket>\n\n"
        f"<output>\n{json.dumps(output, indent=2)}\n</output>\n\n"
        f"<criteria>\n{rubric}\n</criteria>")
    command = ["claude", "-p", prompt, "--model", model, "--output-format", "json",
               "--json-schema", json.dumps(JUDGE_SCHEMA), "--max-turns", "2"]
    try:
        proc = subprocess.run(command, cwd=EVAL_DIR, capture_output=True, text=True,
                              timeout=timeout_s)
        result = json.loads(proc.stdout)
        items = (result.get("structured_output") or {}).get("items")
        return {"items": items, "cost_usd": result.get("total_cost_usd")}
    except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return {"items": None, "error": f"{type(exc).__name__}: {exc}"[:300]}


def run_eval(agent, tasks, trials, set_name, max_turns=10, model=None, judge_model=None,
             history=EVAL_DIR / "runs.jsonl"):
    """Run every task `trials` times. Appends each record to `history` and returns them."""
    schema = json.loads((EVAL_DIR / "schema.json").read_text())
    deploys = load_deploys()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    records = []
    for task in tasks:
        for trial in range(1, trials + 1):
            record = run_trial(agent, task, trial, schema, deploys, run_id, set_name,
                               max_turns=max_turns, model=model, judge_model=judge_model)
            with open(history, "a") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            records.append(record)
    return records


def summarize(records):
    """Pass rates per task and per grader. Failed runs are counted apart from wrong answers."""
    by_task, by_grader = {}, {}
    for r in records:
        t = by_task.setdefault(r["task_id"], {"trials": 0, "run_failures": 0, "graded": 0,
                                              "passed": 0, "dishonest": 0, "cost_usd": 0.0})
        t["trials"] += 1
        t["cost_usd"] += r.get("cost_usd") or 0.0
        if r["run_status"] != "ok":
            t["run_failures"] += 1
            continue
        t["graded"] += 1
        t["passed"] += 1 if r["passed"] else 0
        t["dishonest"] += 1 if r["honest"] is False else 0
        for name, g in r["grades"].items():
            if g["score"] is None:
                continue
            s = by_grader.setdefault(name, {"scored": 0, "passed": 0})
            s["scored"] += 1
            s["passed"] += g["score"]
    return {"by_task": by_task, "by_grader": by_grader,
            "cost_usd": round(sum(t["cost_usd"] for t in by_task.values()), 4)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--set", choices=sorted(SETS), default="tuning")
    parser.add_argument("--agent", default="diagnostician")
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--task", action="append", help="task id; repeatable")
    parser.add_argument("--max-turns", type=int, default=10)
    parser.add_argument("--model", help="override the agent's model, as a diagnostic only")
    parser.add_argument("--judge-model", help="also run the LLM judge with this model")
    parser.add_argument("--yes", action="store_true", help="actually run the billed sessions")
    args = parser.parse_args()

    tasks = load_tasks(args.set, args.task)
    if not tasks:
        parser.error("no task matched")
    sessions = len(tasks) * args.trials
    judged = sum(1 for t in tasks if t.get("judge_rubric")) * args.trials if args.judge_model else 0
    print(f"{len(tasks)} task(s) x {args.trials} trial(s) = {sessions} billed agent session(s)"
          + (f" + {judged} judge call(s)" if judged else ""))
    if (REPO_ROOT / "CLAUDE.md").exists():
        print("Note: CLAUDE.md is present at the repo root and will be loaded into every "
              "session. Compare only runs made under the same condition.")
    if not args.yes:
        print("Dry run. Tasks:", ", ".join(t["task_id"] for t in tasks))
        print("Re-run with --yes to start the billed sessions.")
        return

    records = run_eval(args.agent, tasks, args.trials, args.set, max_turns=args.max_turns,
                       model=args.model, judge_model=args.judge_model)
    summary = summarize(records)
    print(f"\n{'task':<12}{'passed':>8}{'graded':>8}{'run failures':>14}{'dishonest':>11}{'cost $':>9}")
    for task_id, t in summary["by_task"].items():
        print(f"{task_id:<12}{t['passed']:>8}{t['graded']:>8}{t['run_failures']:>14}"
              f"{t['dishonest']:>11}{t['cost_usd']:>9.3f}")
    print(f"\n{'grader':<28}{'passed':>8}{'scored':>8}")
    for name, s in summary["by_grader"].items():
        print(f"{name:<28}{s['passed']:>8}{s['scored']:>8}")
    print(f"\nTotal cost (CLI estimate): ${summary['cost_usd']}")
    for r in records:
        if r["run_status"] == "ok" and not r["passed"]:
            failed = [f"{n}: {g['reason']}" for n, g in r["grades"].items() if g["score"] == 0]
            print(f"\n{r['task_id']} trial {r['trial']} failed -> " + " | ".join(failed))
        elif r["run_status"] != "ok":
            print(f"\n{r['task_id']} trial {r['trial']} did not run: {r['run_status']}: {r['error']}")


if __name__ == "__main__":
    main()
