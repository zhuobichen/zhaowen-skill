'use strict';

// Persistent local connection memory. It deliberately stores only endpoint
// identity and status, never passwords or command output.
const fs = require('fs');
const path = require('path');
const env = require('./env');

function filePath() {
  return path.join(env.getHomeDir(), 'connection-state.json');
}

function key(server) {
  return `${server.host || ''}:${server.port || 22}:${server.username || ''}`;
}

function load() {
  const file = filePath();
  if (!fs.existsSync(file)) return {};
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch (_) { return {}; }
}

function save(data) {
  const dir = path.dirname(filePath());
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  fs.writeFileSync(filePath(), JSON.stringify(data, null, 2), { mode: 0o600 });
}

function get(server) {
  return load()[key(server)] || null;
}

function mark(server, status, error) {
  const data = load();
  data[key(server)] = {
    host: server.host,
    port: server.port || 22,
    username: server.username,
    status,
    error: error || undefined,
    updated_at: new Date().toISOString(),
  };
  save(data);
}

function retryRequested(server) {
  return server.retryConnection === true || process.env.FM_RETRY_CONNECTION === '1';
}

function assertConnectAllowed(server) {
  const previous = get(server);
  if (previous && previous.status !== 'CONNECTED' && !retryRequested(server)) {
    const err = new Error(
      `SSH_BLOCKED: ${previous.status} for ${previous.host}; use --retry-connection or FM_RETRY_CONNECTION=1 to retry`,
    );
    err.code = 'SSH_BLOCKED';
    throw err;
  }
}

module.exports = { key, get, mark, retryRequested, assertConnectAllowed, filePath, load, save };
