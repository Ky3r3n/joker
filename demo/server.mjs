// Demo UI for the Always-On Ops Agent. Zero dependencies (Node 18+).
// Reads traces/<run_id>/ and resolutions/<ticket>.md and serves a single page.
// Listens on 127.0.0.1 only.  Usage:  node demo/server.mjs
//   REPO_ROOT=<dir>  where traces/ and resolutions/ live (default: repo root)
//   PORT=<n>         default 4173
import http from "node:http";
import fs from "node:fs/promises";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(process.env.REPO_ROOT || path.join(here, ".."));
const PORT = Number(process.env.PORT || 4173);
const HOST = "127.0.0.1";

const RUN_ID = /^run-[0-9A-Za-z_-]{1,40}$/;
const TICKET_ID = /^PROD-\d{1,8}$/;

const json = (res, code, body) => {
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(body));
};

const readText = async (p) => {
  try { return await fs.readFile(p, "utf8"); } catch { return null; }
};
const parseJson = (s) => { try { return JSON.parse(s); } catch { return null; } };

async function listRuns() {
  let names = [];
  try { names = await fs.readdir(path.join(ROOT, "traces")); } catch { return []; }
  const runs = [];
  for (const id of names.filter((n) => RUN_ID.test(n))) {
    const lines = ((await readText(path.join(ROOT, "traces", id, "events.jsonl"))) || "")
      .split("\n").map((l) => parseJson(l)).filter(Boolean);
    const close = lines.find((e) => e.step === "close");
    const any = lines[0] || {};
    const ticket = lines.map((e) => e.ticket_id).find(Boolean) || null;
    runs.push({
      run_id: id,
      status: close ? close.run_status : "RUNNING",
      ticket_id: ticket,
      started_at: any.started_at || null,
      events: lines.length,
    });
  }
  return runs.sort((a, b) => (a.run_id < b.run_id ? 1 : -1));
}

async function runDetail(id) {
  const dir = path.join(ROOT, "traces", id);
  let files = [];
  try { files = await fs.readdir(dir); } catch { return null; }
  const events = ((await readText(path.join(dir, "events.jsonl"))) || "")
    .split("\n").map((l) => parseJson(l)).filter(Boolean);
  const steps = {};
  for (const f of files.filter((n) => /^\d+-.*\.json$/.test(n))) {
    const ev = parseJson(await readText(path.join(dir, f)));
    if (ev) steps[f] = ev;
  }
  const ticket = events.map((e) => e.ticket_id).find(Boolean) || null;
  let resolution = null;
  if (ticket && TICKET_ID.test(ticket)) {
    resolution = await readText(path.join(ROOT, "resolutions", `${ticket}.md`));
  }
  return { run_id: id, events, steps, ticket_id: ticket, resolution };
}

// --- launching a run (one at a time) ---
let job = null; // { pid, startedAt, ticket, lines, done, code }
const pushLog = (chunk) => {
  for (const l of String(chunk).split(/\r?\n/)) if (l.trim()) job.lines.push(l);
  if (job.lines.length > 400) job.lines.splice(0, job.lines.length - 400);
};

function startRun(ticket) {
  if (job && !job.done) return { error: "A run is already in progress." };
  const prompt = ticket
    ? `Process ticket ${ticket} end to end.`
    : "Process the most relevant open ticket end to end.";
  job = { startedAt: new Date().toISOString(), ticket: ticket || null, lines: [], done: false, code: null };
  // Fixed arguments only; the ticket id is validated against TICKET_ID before this point.
  const child = spawn(
    "claude",
    ["-p", prompt, "--agent", "ops-orchestrator", "--permission-mode", "acceptEdits",
     "--allowedTools", "Bash(date:*)"],
    { cwd: ROOT, shell: process.platform === "win32", windowsHide: true },
  );
  job.pid = child.pid;
  child.stdout.on("data", pushLog);
  child.stderr.on("data", pushLog);
  child.on("error", (e) => { pushLog(`launch error: ${e.message}`); job.done = true; job.code = -1; });
  child.on("close", (code) => { job.done = true; job.code = code; });
  return { started: true };
}

const readBody = (req) => new Promise((resolve) => {
  let b = "";
  req.on("data", (c) => { b += c; if (b.length > 4096) req.destroy(); });
  req.on("end", () => resolve(parseJson(b) || {}));
});

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://${HOST}`);
  try {
    if (req.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {
      const html = await fs.readFile(path.join(here, "index.html"));
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      return res.end(html);
    }
    if (req.method === "GET" && url.pathname === "/api/runs") return json(res, 200, await listRuns());
    if (req.method === "GET" && url.pathname.startsWith("/api/runs/")) {
      const id = decodeURIComponent(url.pathname.slice("/api/runs/".length));
      if (!RUN_ID.test(id)) return json(res, 400, { error: "bad run id" });
      const d = await runDetail(id);
      return d ? json(res, 200, d) : json(res, 404, { error: "not found" });
    }
    if (req.method === "GET" && url.pathname === "/api/status") {
      return json(res, 200, job ? { running: !job.done, code: job.code, startedAt: job.startedAt,
        ticket: job.ticket, tail: job.lines.slice(-30) } : { running: false });
    }
    if (req.method === "POST" && url.pathname === "/api/start") {
      // Same-origin only: refuse cross-site form posts.
      const origin = req.headers.origin;
      if (origin && origin !== `http://${req.headers.host}`) return json(res, 403, { error: "forbidden" });
      const body = await readBody(req);
      if (body.ticket && !TICKET_ID.test(String(body.ticket))) return json(res, 400, { error: "bad ticket id" });
      const r = startRun(body.ticket ? String(body.ticket) : null);
      return json(res, r.error ? 409 : 202, r);
    }
    json(res, 404, { error: "not found" });
  } catch (e) {
    json(res, 500, { error: String(e.message || e) });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`Ops agent demo  ->  http://localhost:${PORT}   (reading ${ROOT})`);
});
