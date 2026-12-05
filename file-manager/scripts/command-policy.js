'use strict';

// Commands that are safe for remote read-only inspection. Shell composition is
// allowed, but redirection and every command outside this set are rejected.
const READ_ONLY_COMMANDS = new Set([
  '.', 'awk', 'cat', 'command', 'df', 'echo', 'free', 'getconf',
  'grep', 'hostname', 'ip', 'lscpu', 'nproc', 'printf', 'ps', 'test',
  'timeout', 'true', 'uname', 'uptime',
]);

const WRITE_OR_CONTROL = /\b(?:rm|mv|cp|mkdir|rmdir|touch|chmod|chown|chgrp|dd|mkfs|mount|umount|systemctl|service|reboot|shutdown|halt|kill|pkill|killall|passwd|useradd|userdel|groupadd|sudo|su|ssh|scp|sftp)\b/i;

function commandNames(command) {
  return command
    .replace(/'[^']*'|"[^"]*"/g, ' ')
    .split(/[;|&()\n]+/)
    .map((part) => part.trim().split(/\s+/)[0])
    .filter(Boolean)
    .map((name) => name.replace(/^.*\//, ''));
}

function isExactAllowlisted(command, server = {}) {
  return Array.isArray(server.commandAllowlist)
    && server.commandAllowlist.some((allowed) => allowed === command);
}

function assertCommandAllowed(command, server = {}) {
  if (typeof command !== 'string' || !command.trim()) {
    throw new Error('COMMAND_BLOCKED: remote command must be a non-empty string');
  }
  if (isExactAllowlisted(command, server)) return;
  if (/[<>`\r]/.test(command) || WRITE_OR_CONTROL.test(command)) {
    throw new Error('COMMAND_BLOCKED: command is not read-only; add the exact command to commandAllowlist to explicitly allow it');
  }
  const names = commandNames(command);
  const unknown = names.filter((name) => !READ_ONLY_COMMANDS.has(name));
  if (unknown.length) {
    throw new Error(`COMMAND_BLOCKED: command(s) not in read-only allowlist: ${unknown.join(', ')}`);
  }
}

function assertWriteAllowed(operation, server = {}) {
  const allowlist = Array.isArray(server.writeAllowlist) ? server.writeAllowlist : [];
  if (server.allowWrite === true && allowlist.includes(operation)) return;
  throw new Error(
    `WRITE_BLOCKED: ${operation} requires allowWrite=true and an exact writeAllowlist entry`,
  );
}

module.exports = { READ_ONLY_COMMANDS, assertCommandAllowed, assertWriteAllowed };
