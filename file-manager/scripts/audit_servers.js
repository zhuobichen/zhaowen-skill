'use strict';

const fs = require('fs');
const path = require('path');
const ssh = require('./ssh');

const sourcePath = 'C:\\Users\\chenlizhuo\\.codex\\attachments\\15a8776b-019a-4c4d-a658-23ceebc1b775\\pasted-text.txt';
const outDir = path.resolve(__dirname, '..', 'outputs', '01a05ab7-dbeb-79e2-aed6-78ec5227b273');
const rewrite = process.env.FM_HOST_REWRITE || '';
const [rewriteFrom, rewriteTo] = rewrite.split(':');
const outputSuffix = rewriteFrom && rewriteTo ? `_${rewriteFrom}_to_${rewriteTo}` : '';
const outPath = path.join(outDir, `server_resource_audit${outputSuffix}.json`);
const csvPath = path.join(outDir, `server_resource_audit${outputSuffix}.csv`);
const reportPath = path.join(outDir, `server_resource_evaluation${outputSuffix}.md`);

const raw = fs.readFileSync(sourcePath, 'utf8');
const lines = raw.split(/\r?\n/).filter((line) => line.trim());
const rows = lines.slice(1).map((line) => {
  const cells = line.split('\t');
  while (cells.length < 9) cells.push('');
  return cells.slice(0, 9).map((v) => v.trim());
});

const inspectCommand = [
  'printf "__FM_BEGIN__\\n"',
  'hostname 2>/dev/null || true',
  'printf "__FM_UNAME__\\n"',
  'uname -srmo 2>/dev/null || true',
  'printf "__FM_OS__\\n"',
  '(. /etc/os-release 2>/dev/null; printf "%s %s\\n" "${PRETTY_NAME:-}" "${VERSION_ID:-}")',
  'printf "__FM_CPU__\\n"',
  '(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || true)',
  '(lscpu 2>/dev/null | awk -F: \'/Model name|Socket|Core\\(s\\) per socket|Thread\\(s\\) per core/ {gsub(/^ +| +$/, "", $2); printf "%s=%s; ", $1, $2}\' || true)',
  'printf "\\n__FM_MEM__\\n"',
  '(free -m 2>/dev/null || true)',
  'printf "__FM_DISK__\\n"',
  '(timeout 8s df -P -x tmpfs -x devtmpfs 2>/dev/null || timeout 8s df -P 2>/dev/null || true)',
  'printf "__FM_NET__\\n"',
  '(ip -brief addr 2>/dev/null || hostname -I 2>/dev/null || true)',
  'printf "__FM_UPTIME__\\n"',
  '(uptime 2>/dev/null || true)',
  'printf "__FM_END__\\n"',
].join('; ');

function parseOutput(stdout) {
  const sections = {};
  const markers = [
    ['__FM_UNAME__', '__FM_OS__', 'uname'],
    ['__FM_OS__', '__FM_CPU__', 'os'],
    ['__FM_CPU__', '__FM_MEM__', 'cpu'],
    ['__FM_MEM__', '__FM_DISK__', 'memory'],
    ['__FM_DISK__', '__FM_NET__', 'disk'],
    ['__FM_NET__', '__FM_UPTIME__', 'network'],
    ['__FM_UPTIME__', '__FM_END__', 'uptime'],
  ];
  const begin = stdout.indexOf('__FM_BEGIN__');
  sections.hostname = begin >= 0
    ? stdout.slice(begin + '__FM_BEGIN__'.length, stdout.indexOf('__FM_UNAME__', begin)).trim()
    : '';
  for (const [startMarker, endMarker, key] of markers) {
    const start = stdout.indexOf(startMarker);
    const end = stdout.indexOf(endMarker, start + startMarker.length);
    sections[key] = start >= 0 && end >= 0
      ? stdout.slice(start + startMarker.length, end).trim()
      : '';
  }
  return sections;
}

async function auditOne(row, index) {
  const [vendor, os, host, username, password, adminPassword, adminUser, adminPass, note] = row;
  const targetHost = rewriteFrom && rewriteTo
    ? host.replace(new RegExp(`(^|\\.)${rewriteFrom}(?=\\.)`), `$1${rewriteTo}`)
    : host;
  const base = { index: index + 1, vendor, declaredOs: os, sourceHost: host, host: targetHost, username, note };
  if (!targetHost || !username || !password || password === '已损失') {
    return { ...base, status: 'SKIPPED_NO_SSH_CREDENTIALS' };
  }
  try {
    const result = await ssh.exec({
      host: targetHost,
      port: 22,
      username,
      password,
      commandAllowlist: [inspectCommand],
    }, inspectCommand);
    return {
      ...base,
      status: result.code === 0 ? 'CONNECTED' : 'COMMAND_EXIT_' + result.code,
      exitCode: result.code,
      stderr: result.stderr.trim(),
      ...parseOutput(result.stdout),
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
      process.stdout.write(`[${i + 1}/${rows.length}] ${rows[i][2]} ... `);
      const result = await auditOne(rows[i], i);
      results[i] = result;
      console.log(result.status);
    }
  };
  await Promise.all(Array.from({ length: 20 }, worker));
  fs.writeFileSync(outPath, JSON.stringify({
    generatedAt: new Date().toISOString(),
    command: 'read-only inventory probe; each SSH connection closed after command completion',
    results,
  }, null, 2));
  const csvHeaders = ['序号', '设备/厂商', '声明系统', 'IP', 'SSH用户', '连接状态', '主机名', '操作系统', 'CPU', '内存', '磁盘', '网络', '运行时间', '错误'];
  const csvEscape = (value) => `"${String(value ?? '').replace(/"/g, '""').replace(/\r?\n/g, ' ')}"`;
  const csvLines = [
    csvHeaders.join(','),
    ...results.map((r) => [
      r.index, r.vendor, r.declaredOs, r.host, r.username, r.status, r.hostname, r.os,
      r.cpu, r.memory, r.disk, r.network, r.uptime, r.error || r.stderr || '',
    ].map(csvEscape).join(',')),
  ];
  fs.writeFileSync(csvPath, '\ufeff' + csvLines.join('\r\n'));
  const connected = results.filter((r) => r.status === 'CONNECTED');
  const failed = results.filter((r) => r.status === 'CONNECT_FAILED');
  const skipped = results.filter((r) => r.status === 'SKIPPED_NO_SSH_CREDENTIALS');
  const authFailed = failed.filter((r) => /authentication methods failed/i.test(r.error || '')).length;
  const handshakeFailed = failed.filter((r) => /handshake/i.test(r.error || '')).length;
  const report = [
    '# 服务器资源连接审计',
    '',
    `- 审计时间：${new Date().toISOString()}`,
    '- 操作范围：仅执行只读系统信息采集；每次命令完成后关闭 SSH 连接。',
    `- 清单总数：${results.length}`,
    `- 成功连接：${connected.length}`,
    `- 认证失败：${authFailed}`,
    `- SSH 握手超时：${handshakeFailed}`,
    `- 因缺少可用 SSH 密码跳过：${skipped.length}`,
    '',
    '## 资源评价',
    '',
    connected.length
      ? '已连接主机的 CPU、内存、磁盘和网络信息见 CSV；可据此汇总容量与利用率。'
      : '本次没有任何主机完成 SSH 认证，因此无法取得真实 CPU、内存、磁盘容量、网卡和负载数据。当前只能确认清单声明为 125 台服务器，系统字段主要为 CentOS 7.9；不能据此推断实际可用资源总量。',
    '',
    '## 建议',
    '',
    '- 先核对 SSH 用户名/密码是否仍有效，并确认本机到 10.166.167.0/24 等网段的路由、防火墙和 22 端口策略。',
    '- 对标记“已损失”的管理端密码记录补充实际 SSH 凭据或改用密钥登录。',
    '- 修复连通性后重新运行审计，再汇总 vCPU、内存、磁盘和运行状态，形成资源池评价。',
    '',
  ].join('\n');
  fs.writeFileSync(reportPath, report);
  console.log(`Wrote ${csvPath}`);
  console.log(`Wrote ${reportPath}`);
  console.log(`Wrote ${outPath}`);
})();
