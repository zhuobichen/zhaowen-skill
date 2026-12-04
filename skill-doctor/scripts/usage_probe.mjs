// 用 @zhuobichen/dsh-capability-audit 的 scan/aggregate 产出使用健康度 JSON。
// 用法：node usage_probe.mjs <DSH_HOME> <审计插件目录>
import { homedir } from "node:os";
import { existsSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [dshHome, pkgDir] = process.argv.slice(2);
if (!dshHome || !pkgDir) {
  console.error("usage: node usage_probe.mjs <DSH_HOME> <audit-pkg-dir>");
  process.exit(2);
}

const { scanSessions } = await import(pathToFileURL(join(pkgDir, "scan.js")).href);
const { aggregate, advise } = await import(pathToFileURL(join(pkgDir, "aggregate.js")).href);

function installedSkills() {
  const roots = [
    join(dshHome, "skills"),
    join(homedir(), ".agents", "skills"),
    join(homedir(), ".claude", "skills"), // 用户实际装 skill 的地方
  ];
  const names = [];
  for (const root of roots) {
    if (!existsSync(root)) continue;
    for (const e of readdirSync(root)) {
      try {
        if (statSync(join(root, e)).isDirectory()) names.push(e);
      } catch {}
    }
  }
  return [...new Set(names)];
}

const scanned = scanSessions(join(dshHome, "sessions"));
const report = aggregate(scanned.sessions, { installedSkills: installedSkills(), examples: false });
const advice = advise(report).map((a) => ({
  severity: a.severity, code: a.kind, subject: a.target, detail: a.advice, evidence: a.evidence,
}));

const skills = (report.skills ?? []).map((s) => ({
  name: s.name,
  availableSince: s.firstAvailableAt ? new Date(s.firstAvailableAt).toISOString().slice(0, 10) : null,
  opportunities: s.opportunities ?? 0,
  triggered: s.triggeredSessions ?? 0,
  missed: s.missed ?? 0,
  triggerRate: s.triggerRate ?? null,
  calls: s.calls ?? 0,
  contextCost: s.contextCost ?? null,
  installed: s.installed !== false,
}));

const mcp = (report.mcp ?? []).map((m) => ({
  name: m.key, calls: m.calls, successRate: m.successRate, avgMs: m.avgMs,
  p95Ms: m.p95Ms, sessions: m.sessions,
  errorTypes: m.errorTypes ?? {},
  daysSinceUse: m.lastUsedAt ? Math.round((Date.now() - m.lastUsedAt) / 86400000) : null,
}));

process.stdout.write(JSON.stringify({
  sessions: scanned.sessions.length,
  skills, mcp, advice,
}, null, 2));
