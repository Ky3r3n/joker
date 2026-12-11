// PreToolUse hook for the compliance-reviewer subagent.
// Allows Read/Glob/Grep only on: compliance-policy.md, contracts/, issues/.
// Anything else is blocked (exit code 2, message on stderr).
import path from "node:path";
import os from "node:os";
import fs from "node:fs";

let raw = "";
for await (const chunk of process.stdin) raw += chunk;

// Audit trail: one line per call, so we can prove the hook ran and what it decided.
const logFile = process.env.COMPLIANCE_HOOK_LOG || path.join(os.tmpdir(), "compliance-reviewer-hook.log");
const audit = (decision, detail) => {
  try {
    fs.appendFileSync(logFile, JSON.stringify({ t: new Date().toISOString(), decision, detail }) + "\n");
  } catch {}
};

const deny = (why) => {
  audit("deny", why);
  process.stderr.write(
    `Blocked: ${why}. You may only read compliance-policy.md, contracts/*.md and issues/<ticket_id>.json.\n`
  );
  process.exit(2);
};

let input;
try {
  input = JSON.parse(raw);
} catch {
  deny("unreadable hook input");
}

const root = path.resolve(process.env.CLAUDE_PROJECT_DIR || input.cwd || process.cwd());
const tool = input.tool_name;
const args = input.tool_input || {};

const norm = (p) => path.resolve(root, String(p));
const rel = (abs) => path.relative(root, abs).split(path.sep).join("/");
const allowedRel = (r) =>
  r === "compliance-policy.md" ||
  r === "contracts" ||
  r.startsWith("contracts/") ||
  r === "issues" ||
  r.startsWith("issues/");
const insideRoot = (r) => r !== ".." && !r.startsWith("../") && !path.isAbsolute(r);

// Static part of a path or glob (stops at the first wildcard).
const staticPrefix = (p) => {
  const parts = String(p).replace(/\\/g, "/").split("/");
  const out = [];
  for (const part of parts) {
    if (/[*?[\]{}]/.test(part)) break;
    out.push(part);
  }
  return out.join("/");
};

const check = (target, { requireStatic = false } = {}) => {
  if (String(target).includes("..")) deny("path traversal");
  const base = requireStatic ? staticPrefix(target) : String(target);
  const r = rel(norm(base || "."));
  if (!insideRoot(r) || !allowedRel(r)) deny(`'${target}' is outside the allowed files`);
};

if (tool === "Read") {
  if (!args.file_path) deny("Read without file_path");
  check(args.file_path);
} else if (tool === "Glob") {
  if (!args.pattern) deny("Glob without pattern");
  const pattern = String(args.pattern);
  // A path equal to the project root adds no information: judge the pattern itself.
  const atRoot = args.path && (rel(norm(args.path)) === "" || rel(norm(args.path)) === ".");
  const basePath = atRoot ? undefined : args.path;
  if (basePath) check(basePath);
  // With no explicit sub-path the pattern itself must point into an allowed place.
  if (!basePath || path.isAbsolute(pattern)) check(pattern, { requireStatic: true });
  else check(path.join(String(basePath), staticPrefix(pattern)));
} else if (tool === "Grep") {
  if (!args.path) deny("Grep must set an explicit path");
  check(args.path);
  if (args.glob && String(args.glob).includes("..")) deny("path traversal");
}
audit("allow", `${tool} ${args.file_path || args.path || args.pattern || ""}`);
process.exit(0);
