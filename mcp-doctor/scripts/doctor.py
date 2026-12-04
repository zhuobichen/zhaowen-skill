#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mcp-doctor —— 本机 MCP server 的静态体检 + 可选握手探活。

设计原则：
  * 配置里 `process.env.X` 要真解析，缺变量必须报（否则运行时才炸）
  * 探活失败要带 stderr 末尾，能定位是启动失败还是协议失败
  * 超时后杀进程树，不留孤儿
  * --selftest 用假 server 证明「好的能过、挂的能抓到」
  * 只读：不改配置、不打印密钥值

用法：
  python doctor.py                       # 静态 + 使用统计
  python doctor.py --probe               # 追真实握手（默认 25s/个，--jobs 并发）
  python doctor.py --probe --only weflow,tencent-docs
  python doctor.py --selftest            # 自检
  python doctor.py --baseline last.json  # 与上次对比
  python doctor.py --json out.json
"""
import argparse
import concurrent.futures as futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HOME = os.path.expanduser("~")
MCP_PLUGIN = "@deepseek-ai/dsh-mcp-client"
SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "AUTH")
PATH_ARG_EXT = (".js", ".mjs", ".cjs", ".ts", ".exe", ".cmd", ".bat", ".py")
ENV_REF_RE = re.compile(r"^process\.env\.([A-Za-z_][A-Za-z0-9_]*)$")

SEVERITY = {
    "no-command": "fail",
    "command-missing": "fail",
    "command-not-on-path": "fail",
    "arg-path-missing": "fail",
    "bad-url": "fail",
    "env-missing": "fail",
    "cwd-missing": "warn",
    "env-empty": "warn",
    "header-empty": "warn",
    "env-short-secret": "warn",
    "unknown-transport": "warn",
    "probe-startup": "fail",
    "probe-timeout": "fail",
    "probe-protocol": "fail",
    "probe-tools-fail": "fail",
    # 逻辑矛盾
    "server-duplicate": "warn",
    "server-enabled-conflict": "warn",
    "transport-conflict": "warn",
    "env-conflict": "warn",
    "tool-collision": "info",
}


def issue(code, msg):
    return (SEVERITY.get(code, "warn"), code, msg)


# ------------------------------------------------------------------ 配置读取
def load_yaml(path):
    try:
        import yaml  # noqa: PLC0415
    except ImportError:
        raise SystemExit("需要 PyYAML：python -m pip install pyyaml")

    class Loader(yaml.SafeLoader):
        pass

    # DSH patch 里用 `!!js process.env.X`；当标量读进来，后面再解析
    Loader.add_multi_constructor("", lambda loader, suffix, node: loader.construct_scalar(node))
    with open(path, encoding="utf-8", errors="replace") as fh:
        return yaml.load(fh, Loader=Loader)  # noqa: S506


def iter_plugin_entries(node):
    if isinstance(node, list):
        for item in node:
            yield from iter_plugin_entries(item)
    elif isinstance(node, dict):
        if "insert" in node:
            yield from iter_plugin_entries(node["insert"])
        if isinstance(node.get("name"), str):
            yield node
        for k, v in node.items():
            if k in ("insert", "name", "id", "config"):
                continue
            if isinstance(v, (list, dict)):
                yield from iter_plugin_entries(v)


def patch_files(profile_dir):
    files = []
    for name in ("cordis.yml", "cordis.patch.yml"):
        p = os.path.join(profile_dir, name)
        if os.path.isfile(p):
            files.append(p)
    nm = os.path.join(profile_dir, "node_modules")
    if os.path.isdir(nm):
        for entry in os.listdir(nm):
            p = os.path.join(nm, entry)
            if entry.startswith("@") and os.path.isdir(p):
                for pkg in os.listdir(p):
                    f = os.path.join(p, pkg, "cordis.patch.yml")
                    if os.path.isfile(f):
                        files.append(f)
            else:
                f = os.path.join(p, "cordis.patch.yml")
                if os.path.isfile(f):
                    files.append(f)
    pj = os.path.join(profile_dir, "package.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as fh:
                deps = (json.load(fh).get("dependencies") or {})
        except Exception:  # noqa: BLE001
            deps = {}
        for spec in deps.values():
            if isinstance(spec, str) and spec.startswith("link:"):
                f = os.path.join(spec[5:], "cordis.patch.yml")
                if os.path.isfile(f):
                    files.append(f)
    return files


def collect_servers(profile_dir):
    """返回 name -> server，并保留同一 name 的全部声明（decls），供矛盾检查用。"""
    servers = {}
    for path in patch_files(profile_dir):
        for entry in iter_plugin_entries(load_yaml(path)):
            if entry.get("name") != MCP_PLUGIN:
                continue
            cfg = entry.get("config") or {}
            name = cfg.get("serverName") or entry.get("id")
            if not name:
                continue
            decl = {
                "transport": cfg.get("transport", "stdio"),
                "command": cfg.get("command"),
                "args": [str(a) for a in (cfg.get("args") or [])],
                "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
                "cwd": cfg.get("cwd"),
                "url": cfg.get("url"),
                "headers": {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()},
                "disabled": bool(entry.get("disabled")),
                "source": path,
            }
            if name in servers:
                servers[name]["decls"].append(decl)
            else:
                servers[name] = dict(decl, name=name, decls=[decl])
    return servers


# ---------------------------------------------------------------- 环境变量
def load_dotenv(path):
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def resolve_value(raw, environ):
    """把 `process.env.X` 解析成实际值；返回 (值, 是否缺失, 变量名)。"""
    m = ENV_REF_RE.match(str(raw).strip())
    if not m:
        return str(raw), False, None
    key = m.group(1)
    if key in environ:
        return environ[key], False, key
    return "", True, key


def static_checks(srv, environ):
    out = []
    remote = str(srv.get("transport") or "").lower() in ("streamable-http", "http", "sse")
    if remote:
        url = str(srv.get("url") or "")
        if not url.startswith(("http://", "https://")):
            out.append(issue("bad-url", "transport=%s 但 url 缺失/不是 http(s)" % srv["transport"]))
        for k, v in (srv.get("headers") or {}).items():
            val, missing, var = resolve_value(v, environ)
            if missing:
                out.append(issue("env-missing", "header %s 引用的 %s 在 .env / 环境变量里不存在" % (k, var)))
            elif not str(val).strip():
                out.append(issue("header-empty", "header %s 解析后是空值" % k))
    else:
        cmd = srv.get("command")
        if not cmd:
            out.append(issue("no-command", "没有 command，无法启动"))
        elif os.path.isabs(cmd):
            if not os.path.exists(cmd):
                out.append(issue("command-missing", "command 路径不存在：%s" % cmd))
        elif shutil.which(cmd) is None:
            out.append(issue("command-not-on-path", "command 不在 PATH 里：%s" % cmd))
        for a in srv.get("args") or []:
            if not isinstance(a, str) or len(a) < 4 or a.startswith(("-", "http")):
                continue
            if ("/" in a or "\\" in a) and a.lower().endswith(PATH_ARG_EXT) and os.path.isabs(a):
                if not os.path.exists(a):
                    out.append(issue("arg-path-missing", "args 里的本地路径不存在：%s" % a))
        cwd = srv.get("cwd")
        if cwd and not os.path.isdir(cwd):
            out.append(issue("cwd-missing", "cwd 不存在：%s" % cwd))
        for k, v in (srv.get("env") or {}).items():
            val, missing, var = resolve_value(v, environ)
            if missing:
                out.append(issue("env-missing", "env %s 引用的 %s 不存在（运行时会是空值）" % (k, var)))
            elif not str(val).strip():
                out.append(issue("env-empty", "env %s 是空值" % k))
            elif any(h in k.upper() for h in SECRET_HINTS) and len(str(val)) < 8:
                out.append(issue("env-short-secret", "env %s 看起来是密钥但过短" % k))
        if srv.get("transport") not in ("stdio", "streamable-http", "http", "sse"):
            out.append(issue("unknown-transport", "transport=%s 不是常见值" % srv.get("transport")))

    # 已禁用的 server 不启用，配置问题不构成故障——降级成提示，避免噪音
    if srv.get("disabled"):
        out = [("info", c + "-disabled", m + "（该 server 已 disabled，可忽略）") for _l, c, m in out]
    return out


def check_contradictions(servers, probes=None):
    """MCP 侧的逻辑矛盾：同名多声明、字段自相矛盾、env 冲突、跨 server 同名工具。"""
    out = []
    for name, srv in sorted(servers.items()):
        decls = srv.get("decls") or []
        if len(decls) < 2:
            continue
        shapes = {(d["transport"], str(d["command"]), tuple(d["args"]), d["disabled"]) for d in decls}
        if len(shapes) > 1:
            out.append(issue("server-duplicate",
                             "同名声明 %d 份且内容不同，生效的取决于 patch 顺序：%s"
                             % (len(decls), "；".join(os.path.basename(str(d["source"]))
                                                      for d in decls))))
        if len({d["disabled"] for d in decls}) > 1:
            out.append(issue("server-enabled-conflict",
                             "同名声明里既有启用又有禁用，实际是否启用说不清"))

    for name, srv in sorted(servers.items()):
        t = str(srv.get("transport") or "").lower()
        if t == "stdio" and srv.get("url"):
            out.append(issue("transport-conflict", "transport=stdio 却配了 url（stdio 不用 url）"))
        if t in ("streamable-http", "http", "sse") and (srv.get("command") or srv.get("args")):
            out.append(issue("transport-conflict",
                             "transport=%s 却配了 command/args（远端 transport 不启动本地进程）" % t))

    seen = {}
    for name, srv in servers.items():
        for k, v in (srv.get("env") or {}).items():
            if ENV_REF_RE.match(str(v).strip()):
                continue
            seen.setdefault(k, {}).setdefault(str(v), set()).add(name)
    for k, vals in sorted(seen.items()):
        if len(vals) < 2:
            continue
        who = "；".join("%s ← %s" % (v, ", ".join(sorted(ns))) for v, ns in sorted(vals.items()))
        out.append(issue("env-conflict", "env %s 在不同 server 上取值不同：%s" % (k, who)))

    if probes:
        owners = {}
        for name, p in probes.items():
            for tool in p.get("toolNames") or []:
                owners.setdefault(tool, set()).add(name)
        for tool, names in sorted(owners.items()):
            if len(names) > 1:
                out.append(issue("tool-collision",
                                 "工具名 `%s` 同时出现在 %s" % (tool, ", ".join(sorted(names)))))
    return out


# ------------------------------------------------------------------- 探活
class LineReader(threading.Thread):
    def __init__(self, stream, sink):
        super().__init__(daemon=True)
        self.stream = stream
        self.sink = sink

    def run(self):
        try:
            for line in self.stream:
                self.sink.append(line.rstrip())
        except Exception:  # noqa: BLE001
            pass


def kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def probe(srv, environ, timeout=25.0):
    cmd = srv.get("command")
    if cmd and os.path.isabs(cmd) and not os.path.exists(cmd):
        return {"ok": False, "code": "probe-startup", "error": "command 不存在"}
    argv = [cmd if os.path.isabs(str(cmd)) else (shutil.which(cmd) or cmd)] + list(srv.get("args") or [])
    env = dict(os.environ)
    for k, v in (srv.get("env") or {}).items():
        val, missing, _var = resolve_value(v, environ)
        env[k] = "" if missing else str(val)
    cwd = srv.get("cwd") if srv.get("cwd") and os.path.isdir(srv["cwd"]) else None
    started = time.time()
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", cwd=cwd, env=env, bufsize=1)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": "probe-startup", "error": "启动失败：%s" % e}

    out_lines, err_lines = [], []
    LineReader(proc.stdout, out_lines).start()
    err_thread = LineReader(proc.stderr, err_lines)
    err_thread.start()

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def wait_for(msg_id, deadline):
        while time.time() < deadline:
            for line in list(out_lines):
                try:
                    msg = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if msg.get("id") == msg_id:
                    return msg
            if proc.poll() is not None:
                return None
            time.sleep(0.05)
        return None

    deadline = started + timeout
    try:
        try:
            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "mcp-doctor", "version": "1.0"}}})
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "code": "probe-startup", "error": "写入失败（进程可能已退出）：%s" % e}
        init = wait_for(1, deadline)
        if init is None:
            tail = " | ".join(err_lines[-3:])[:300]
            if proc.poll() is not None:
                return {"ok": False, "code": "probe-startup",
                        "error": "进程提前退出（code=%s）：%s" % (proc.poll(), tail)}
            return {"ok": False, "code": "probe-timeout",
                    "error": "initialize 超时 %.0fs%s" % (timeout, ("；stderr: " + tail) if tail else "")}
        if "error" in init:
            return {"ok": False, "code": "probe-protocol",
                    "error": "initialize 报错：%s" % json.dumps(init["error"], ensure_ascii=False)[:200]}
        result = init.get("result") or {}
        try:
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "code": "probe-startup", "error": "握手后写入失败：%s" % e}
        tools = wait_for(2, deadline)
        ms = int((time.time() - started) * 1000)
        if tools is None:
            return {"ok": False, "code": "probe-timeout", "error": "tools/list 超时 %.0fs" % timeout}
        if "error" in tools:
            return {"ok": False, "code": "probe-tools-fail",
                    "error": "tools/list 报错：%s" % json.dumps(tools["error"], ensure_ascii=False)[:200]}
        n = len(((tools.get("result") or {}).get("tools") or []))
        names = [t.get("name") for t in ((tools.get("result") or {}).get("tools") or [])
                 if isinstance(t, dict) and t.get("name")]
        return {"ok": True, "ms": ms, "tools": n, "toolNames": names[:200],
                "serverInfo": (result.get("serverInfo") or {}).get("name"),
                "protocolVersion": result.get("protocolVersion")}
    finally:
        kill_tree(proc)


# ------------------------------------------------------------------- usage
def usage_stats(probe_script, dsh_home, audit_pkg):
    if not (probe_script and os.path.isfile(probe_script) and os.path.isdir(audit_pkg)):
        return None
    try:
        res = subprocess.run(["node", probe_script, dsh_home, audit_pkg],
                             capture_output=True, text=True, encoding="utf-8", timeout=600)
        if res.returncode != 0:
            return None
        return json.loads(res.stdout)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- baseline
def issue_keys(checks, probes):
    keys = set()
    for name, items in checks.items():
        for lvl, code, msg in items:
            keys.add("%s|%s|%s" % (name, code, msg))
    for name, p in probes.items():
        if not p.get("ok"):
            keys.add("%s|%s|%s" % (name, p.get("code", "probe"), p.get("error", "")[:80]))
    return keys


def diff_baseline(cur, path):
    try:
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    return {"added": sorted(cur - set(old.get("keys", []))),
            "fixed": sorted(set(old.get("keys", [])) - cur),
            "at": old.get("generatedAt")}


# ------------------------------------------------------------------ render
def render(servers, checks, probes, usage, delta):
    nfail = sum(1 for v in checks.values() for i in v if i[0] == "fail")
    nwarn = sum(1 for v in checks.values() for i in v if i[0] == "warn")
    pfail = sum(1 for p in probes.values() if not p.get("ok"))
    L = ["# mcp-doctor 体检报告", ""]
    L.append("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    L.append("- MCP server：%d 个" % len(servers))
    L.append("- 静态：失败 %d / 警告 %d；探活：%s" % (
        nfail, nwarn, "失败 %d" % pfail if probes else "未执行（加 --probe）"))
    if delta:
        L.append("- 与基线（%s）：新增 %d 条，已修好 %d 条" %
                 (delta["at"], len(delta["added"]), len(delta["fixed"])))
    L.append("")
    if delta and delta["added"]:
        L.append("## 本周新增问题")
        for k in delta["added"][:40]:
            L.append("- %s" % k.replace("|", " · "))
        L.append("")
    if delta and delta["fixed"]:
        L.append("## 已修好")
        for k in delta["fixed"][:40]:
            L.append("- %s" % k.replace("|", " · "))
        L.append("")

    L.append("## 清单")
    L.append("")
    L.append("| server | transport | 静态 | 探活 |")
    L.append("|---|---|---|---|")
    for s in servers:
        items = checks.get(s["name"], [])
        st = "OK" if not items else "；".join("%s:%s" % (i[0], i[1]) for i in items)
        p = probes.get(s["name"])
        if p is None:
            ps = "-"
        elif p.get("skipped") == "disabled":
            ps = "（已禁用）"
        elif p.get("ok"):
            ps = "%sms / %s 工具" % (p.get("ms"), p.get("tools"))
        else:
            ps = "失败：%s" % p.get("code")
        L.append("| %s | %s%s | %s | %s |" % (
            s["name"], s.get("transport"), "（禁用）" if s.get("disabled") else "", st, ps))
    L.append("")

    detail = [(n, i) for n, v in checks.items() for i in v]
    if detail:
        L.append("## 静态问题")
        for n, (lvl, code, msg) in detail:
            L.append("- `%s` [%s] %s：%s" % (n, lvl, code, msg))
        L.append("")
    if probes:
        fails = {n: p for n, p in probes.items() if not p.get("ok")}
        if fails:
            L.append("## 探活失败")
            for n, p in fails.items():
                L.append("- `%s` %s：%s" % (n, p.get("code"), p.get("error")))
            L.append("")
    if usage and usage.get("mcp"):
        L.append("## 使用健康度（DSH 会话日志）")
        L.append("")
        L.append("| server | 调用 | 成功率 | 均耗时 | p95 | 会话 | 最后使用 |")
        L.append("|---|---|---|---|---|---|---|")
        for m in sorted(usage["mcp"], key=lambda x: -(x.get("calls") or 0))[:25]:
            sr = m.get("successRate")
            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                m["name"], m.get("calls", 0),
                "-" if sr is None else "%.0f%%" % (sr * 100),
                "-" if m.get("avgMs") is None else "%.0fms" % m["avgMs"],
                "-" if m.get("p95Ms") is None else "%.0fms" % m["p95Ms"],
                m.get("sessions", 0),
                "%sd前" % m["daysSinceUse"] if m.get("daysSinceUse") is not None else "-"))
        bad = [a for a in (usage.get("advice") or []) if str(a.get("code", "")).startswith("mcp-")]
        if bad:
            L.append("")
            L.append("### 建议")
            for a in bad:
                L.append("- [%s] %s · %s：%s" % (a["severity"], a["code"], a["subject"], a["detail"]))
    if not detail and not probes:
        L.append("没有发现问题（未探活）。")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- selftest
FAKE = r'''import json, sys, time
mode = sys.argv[1]
if mode == "crash":
    print("boom: cannot start", file=sys.stderr); sys.exit(3)
for line in sys.stdin:
    try:
        msg = json.loads(line)
    except Exception:
        continue
    mid = msg.get("id")
    if msg.get("method") == "initialize":
        if mode == "hang":
            time.sleep(120); continue
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-" + mode, "version": "0"}}}), flush=True)
    elif msg.get("method") == "tools/list":
        if mode == "notools":
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no tools"}}), flush=True)
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "a"}, {"name": "b"}]}}), flush=True)
    elif mid is None:
        pass
'''


def selftest():
    tmp = tempfile.mkdtemp(prefix="mcp-doctor-selftest-")
    prof = os.path.join(tmp, "profile")
    os.makedirs(prof)
    fake = os.path.join(tmp, "fake_server.py")
    with open(fake, "w", encoding="utf-8") as fh:
        fh.write(FAKE)
    py = sys.executable.replace("\\", "/")

    cfg = {"insert": []}
    for name, mode in (("fake-good", "good"), ("fake-hang", "hang"),
                       ("fake-crash", "crash"), ("fake-notools", "notools")):
        cfg["insert"].append({
            "id": name, "name": MCP_PLUGIN,
            "config": {"serverName": name, "transport": "stdio",
                       "command": py, "args": [fake, mode]},
        })
    cfg["insert"].append({
        "id": "fake-missing-env", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-missing-env", "transport": "stdio",
                   "command": py, "args": [fake, "good"],
                   "env": {"SOME_TOKEN": "process.env.DOES_NOT_EXIST_XYZ"}},
    })
    # 已禁用的 server 带缺变量：不该算 fail
    cfg["insert"].append({
        "id": "fake-disabled", "name": MCP_PLUGIN, "disabled": True,
        "config": {"serverName": "fake-disabled", "transport": "stdio",
                   "command": py, "args": [fake, "good"],
                   "env": {"SOME_TOKEN": "process.env.DOES_NOT_EXIST_XYZ"}},
    })
    # 矛盾样本
    cfg["insert"].append({
        "id": "fake-dup", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-dup", "transport": "stdio",
                   "command": py, "args": [fake, "good"]},
    })
    cfg["insert"].append({
        "id": "fake-dup-2", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-dup", "transport": "stdio",
                   "command": py, "args": [fake, "notools"]},
    })
    cfg["insert"].append({
        "id": "fake-env-1", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-env-1", "transport": "stdio",
                   "command": py, "args": [fake, "good"], "env": {"REGION": "ap-guangzhou"}},
    })
    cfg["insert"].append({
        "id": "fake-env-2", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-env-2", "transport": "stdio",
                   "command": py, "args": [fake, "good"], "env": {"REGION": "ap-shanghai"}},
    })
    cfg["insert"].append({
        "id": "fake-transport", "name": MCP_PLUGIN,
        "config": {"serverName": "fake-transport", "transport": "stdio",
                   "command": py, "args": [fake, "good"], "url": "https://example.com/mcp"},
    })
    with open(os.path.join(prof, "cordis.patch.yml"), "w", encoding="utf-8") as fh:
        fh.write("")
        json_text = json.dumps(cfg)

    # 直接写 YAML（用 PyYAML dump 保证格式）
    import yaml  # noqa: PLC0415
    with open(os.path.join(prof, "cordis.patch.yml"), "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, allow_unicode=True)

    servers = collect_servers(prof)
    environ = dict(os.environ)
    environ.pop("DOES_NOT_EXIST_XYZ", None)
    checks = {n: static_checks(s, environ) for n, s in servers.items()}
    probes = {}
    for n in ("fake-good", "fake-hang", "fake-crash", "fake-notools",
              "fake-dup", "fake-dup-2"):
        if n in servers:
            probes[n] = probe(servers[n], environ, timeout=6)
    contradictions = check_contradictions(servers, probes)
    cont_codes = {c for _l, c, _m in contradictions}
    checks["（跨 server）"] = contradictions

    got_static = {c for v in checks.values() for _l, c, _m in v}
    hard_static = {c for v in checks.values() for l, c, _m in v if l == "fail"}
    checks_ok = (
        len(servers) == 10
        and "env-missing" in got_static
        and "env-missing-disabled" in got_static
        and "env-missing" in hard_static
        and probes.get("fake-good", {}).get("ok") is True
        and probes["fake-good"].get("tools") == 2
        and probes.get("fake-hang", {}).get("code") == "probe-timeout"
        and probes.get("fake-crash", {}).get("code") == "probe-startup"
        and probes.get("fake-notools", {}).get("code") == "probe-tools-fail"
        and {"server-duplicate", "env-conflict", "transport-conflict"} <= cont_codes
    )
    print("自检：11 个假 server（含 disable / 重复声明 / env 冲突 / transport 矛盾）")
    print("  采集到 server：%d" % len(servers))
    print("  静态检出：%s" % (sorted(got_static) or "无"))
    for n in ("fake-good", "fake-hang", "fake-crash", "fake-notools"):
        p = probes.get(n) or {}
        print("  %-12s -> %s" % (n, "OK %sms / %s 工具" % (p.get("ms"), p.get("tools"))
                                if p.get("ok") else p.get("code")))
    print("结果：%s" % ("PASS" if checks_ok else "FAIL"))
    return 0 if checks_ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsh-home", default=os.environ.get("DSH_HOME", ""))
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--baseline", default="")
    ap.add_argument("--no-usage", action="store_true")
    ap.add_argument("--fail-on", choices=["fail", "warn", "never"], default="fail")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    home = a.dsh_home or os.path.join(HOME, ".dsh")
    if not os.path.isdir(home):
        raise SystemExit("找不到 DSH_HOME：%s" % home)
    profiles = os.path.join(home, "profiles")
    servers = {}
    for prof in ("web", "headless"):
        d = os.path.join(profiles, prof)
        if not os.path.isdir(d):
            continue
        for n, s in collect_servers(d).items():
            if n in servers:
                servers[n]["decls"].extend(s.get("decls") or [])
            else:
                servers[n] = s
    if not servers:
        raise SystemExit("没有在 profile 的 cordis*.yml 里找到 MCP server 定义")

    environ = dict(os.environ)
    environ.update(load_dotenv(os.path.join(home, ".env")))
    order = sorted(servers)
    checks = {n: static_checks(servers[n], environ) for n in order}

    probes = {}
    if a.probe:
        only = {x.strip() for x in a.only.split(",") if x.strip()}
        todo = [n for n in order if not only or n in only]
        for n in todo:
            if servers[n].get("disabled"):
                probes[n] = {"ok": True, "ms": 0, "tools": -1, "skipped": "disabled"}
                continue
            if str(servers[n].get("transport")).lower() != "stdio":
                probes[n] = {"ok": True, "ms": 0, "tools": -1,
                             "serverInfo": "(非 stdio，未握手)", "protocolVersion": None}
        stdio = [n for n in todo if n not in probes]
        print("探活 %d 个 server（并发 %d）…" % (len(stdio), a.jobs), file=sys.stderr, flush=True)
        with futures.ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
            futs = {pool.submit(probe, servers[n], environ, a.timeout): n for n in stdio}
            for fut in futures.as_completed(futs):
                n = futs[fut]
                try:
                    probes[n] = fut.result()
                except Exception as e:  # noqa: BLE001
                    probes[n] = {"ok": False, "code": "probe-startup", "error": str(e)}
                print("  %s -> %s" % (n, "ok" if probes[n].get("ok") else probes[n].get("code")),
                      file=sys.stderr, flush=True)

    usage = None
    if not a.no_usage:
        probe_script = os.path.join(HOME, ".claude", "skills", "skill-doctor",
                                    "scripts", "usage_probe.mjs")
        audit_pkg = os.path.join(profiles, "web", "node_modules",
                                 "@zhuobichen", "dsh-capability-audit")
        usage = usage_stats(probe_script, home, audit_pkg)

    keys = issue_keys(checks, probes)
    contradictions = check_contradictions(servers, probes)
    if contradictions:
        checks.setdefault("（跨 server / 自身矛盾）", []).extend(contradictions)
        keys |= {"%s|%s|%s" % ("（跨 server）", c, m) for _l, c, m in contradictions}
    delta = diff_baseline(keys, a.baseline) if a.baseline else None
    print(render([servers[n] for n in order], checks, probes, usage, delta))

    if a.json_out:
        payload = {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "servers": [{k: v for k, v in servers[n].items() if k != "env"}
                        | {"envKeys": sorted(servers[n].get("env") or {})} for n in order],
            "checks": {n: [{"level": l, "code": c, "message": m} for l, c, m in v]
                       for n, v in checks.items()},
            "probes": probes,
            "keys": sorted(keys),
            "usage": usage,
            "delta": delta,
        }
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    if a.fail_on == "never":
        return 0
    hard = any(i[0] == "fail" for v in checks.values() for i in v) or any(
        not p.get("ok") for p in probes.values())
    if a.fail_on == "warn":
        hard = hard or any(i[0] == "warn" for v in checks.values() for i in v)
    return 1 if hard else 0


if __name__ == "__main__":
    sys.exit(main())
