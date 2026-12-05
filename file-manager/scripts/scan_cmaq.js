'use strict';

const fs = require('fs');
const path = require('path');
const ssh = require('./ssh');
const connectionState = require('./connection-state');

const sourcePath = 'C:\\Users\\chenlizhuo\\.codex\\attachments\\15a8776b-019a-4c4d-a658-23ceebc1b775\\pasted-text.txt';
const outDir = path.resolve(__dirname, '..', 'outputs', '01a05ab7-dbeb-79e2-aed6-78ec5227b273');
const outPath = path.join(outDir, 'cmaq_process_scan_167_to_166.json');
const csvPath = path.join(outDir, 'cmaq_process_scan_167_to_166.csv');
const rows = fs.readFileSync(sourcePath, 'utf8').split(/\r?\n/).filter(Boolean).slice(1).map((line) => {
  const cells = line.split('\t');
  while (cells.length < 9) cells.push('');
  return cells.slice(0, 9).map((v) => v.trim());
});
// Inspect only the executable name (`comm`), never username or full command
// arguments. This avoids false positives such as user `cmaq109` or the
// inspection command itself containing the string "cmaq".
const command = "ps -eo pid=,user=,etime=,comm= | awk 'tolower($4) ~ /cmaq|cctm/ {print}'";
if (process.argv.includes('--retry-connection')) process.env.FM_RETRY_CONNECTION = '1';

function targetHost(host) {
  return host.replace(/(^|\.)167(?=\.)/, '$1166');
}

function csvEscape(value) {
  return `"${String(value ?? '').replace(/"/g, '""').replace(/\r?\n/g, ' ')}"`;
}

async function scan(row, index) {
  const [vendor, declaredOs, sourceHost, username, password, , , , note] = row;
  const host = targetHost(sourceHost);
  const base = { index: index + 1, vendor, declaredOs, sourceHost, host, username, note };
  if (!host || !username || !password || password === '已损失') {
    if (host && username) connectionState.mark({ host, port: 22, username }, 'SKIPPED_NO_SSH_CREDENTIALS');
    return { ...base, status: 'SKIPPED_NO_SSH_CREDENTIALS' };
  }
  const previous = connectionState.get({ host, port: 22, username });
  if (previous && previous.status !== 'CONNECTED' && !connectionState.retryRequested({})) {
    return { ...base, status: `SKIPPED_PREVIOUS_${previous.status}`, previousStatus: previous.status };
  }
  try {
    const result = await ssh.exec({
      host, port: 22, username, password, commandTimeout: 15000,
      commandAllowlist: [command],
    }, command);
    const output = result.stdout.trim();
    const processLines = output ? output.split(/\r?\n/).filter(Boolean) : [];
    const activeProcessLines = processLines.filter((line) => !/<defunct>/i.test(line));
    return {
      ...base,
      status: result.code === 0 ? 'SCANNED' : `COMMAND_EXIT_${result.code}`,
      // Zombie `<defunct>` entries are not executing CMAQ. Keep every match
      // for auditability, but count only active processes as running.
      cmaqRunning: activeProcessLines.length > 0,
      processes: output,
      processCount: processLines.length,
      activeProcessCount: activeProcessLines.length,
      defunctProcessCount: processLines.length - activeProcessLines.length,
      error: result.stderr.trim(),
    };
  } catch (error) {
    return { ...base, status: 'CONNECT_FAILED', error: String(error.message || error) };
  }
}

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const results = new Array(rows.length);
  let next = 0;
  const worker = async () => {
    while (true) {
      const i = next++;
      if (i >= rows.length) return;
      process.stdout.write(`[${i + 1}/${rows.length}] ${targetHost(rows[i][2])} ... `);
      results[i] = await scan(rows[i], i);
      console.log(results[i].status + (results[i].cmaqRunning ? ' CMAQ_RUNNING' : ''));
    }
  };
  await Promise.all(Array.from({ length: 12 }, worker));
  const scanned = results.filter((r) => r.status === 'SCANNED');
  const running = scanned.filter((r) => r.cmaqRunning);
  fs.writeFileSync(outPath, JSON.stringify({
    generatedAt: new Date().toISOString(),
    command: 'read-only ps query; each SSH connection closed after command completion',
    totals: { listed: results.length, scanned: scanned.length, cmaqRunning: running.length },
    results,
  }, null, 2));
  const headers = ['序号', '原始IP', '实际IP', 'SSH用户', '扫描状态', 'CMAQ运行中', '进程信息', '错误'];
  const lines = [headers.join(','), ...results.map((r) => [
    r.index, r.sourceHost, r.host, r.username, r.status, r.cmaqRunning ? '是' : '否', r.processes || '', r.error || '',
  ].map(csvEscape).join(','))];
  fs.writeFileSync(csvPath, '\ufeff' + lines.join('\r\n'));
  console.log(`CMAQ running: ${running.length}/${scanned.length} scanned; wrote ${csvPath}`);
})();
