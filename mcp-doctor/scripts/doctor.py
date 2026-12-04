#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mcp-doctor —— 本机 MCP server 的静态体检 + 可选握手探活。

检查项：
  静态（默认都做）：
    1. 从 DSH profile 的 cordis.patch.yml 里读出所有 MCP server 定义
    2. command 能否解析（绝对路径存在 / PATH 里找得到）
    3. args 里出现的本地脚本路径是否存在
    4. cwd 是否存在
    5. env 里空值、疑似密钥缺失（只报键名，不打印值）
  动态（--probe）：
    6. 真的起进程、走 MCP initialize → notifications/initialized → tools/list，
       记延迟与工具数；超时/启动失败/协议错误分类
  使用健康度（可选）：
    7. 读 skill-doctor 的 usage_probe 输出，标出失败率高、慢、久未使用的 server

用法：
  python doctor.py                       # 静态 + 使用统计
  python doctor.py --probe               # 追加握手探活
  python doctor.py --probe --only weflow,tencent-docs
  python doctor.py --json out.json
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time

HOME = os.path.expanduser("~")
MCP_PLUGIN = "@deepseek-ai/dsh-mcp-client"
SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "AUTH")
PATH_ARG_EXT = (".js", ".mjs", ".cjs", ".ts", ".exe", ".cmd", ".bat", ".py")


def load_yaml(path):
    try:
        import yaml  # noqa: PLC0415
    except ImportError:
        raise SystemExit("需要 PyYAML：python -m pip install pyyaml")

    class Loader(yaml.SafeLoader):
        pass

    # DSH 的 patch 里会用 `!!js process.env.X` 这种自定义标签；当成标量读进来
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
        if "name" in node and isinstance(node["name"], str):
            yield node
        for k, v in node.items():
            if k in ("insert", "name", "id", "config"):
                continue
            if isinstance(v, (list, dict)):
                yield from iter_plugin_entries(v)


def patch_files(profile_dir):
    """profile 自己的 patch + 每个已装插件包的 patch（含 link: 依赖的本地包）。"""
    files = []
    for name in ("cordis.yml", "cordis.patch.yml"):
        p = os.path.join(profile_dir, name)
        if os.path.isfile(p):
            files.append(p)
    # node_modules 里的 @scope/pkg/cordis.patch.yml（深度 3）
    nm = os.path.join(profile_dir, "node_modules")
    if os.path.isdir(nm):
        for scope in os.listdir(nm):
            sdir = os.path.join(nm, scope)
            if scope.startswith("@") and os.path.isdir(sdir):
                for pkg in os.listdir(sdir):
                    p = os.path.join(sdir, pkg, "cordis.patch.yml")
                    if os.path.isfile(p):
                        files.append(p)
            else:
                p = os.path.join(sdir, "cordis.patch.yml")
                if os.path.isfile(p):
                    files.append(p)
    # package.json 里 link: 到本地的包
    pj = os.path.join(profile_dir, "package.json")
    if os.path.isfile(pj):
        try:
            with open(pj, encoding="utf-8") as fh:
                deps = json.load(fh).get("dependencies") or {}
        except Exception:  # noqa: BLE001
            deps = {}
        for _n, spec in deps.items():
            if isinstance(spec, str) and spec.startswith("link:"):
                p = os.path.join(spec[5:], "cordis.patch.yml")
                if os.path.isfile(p):
                    files.append(p)
    return files


def collect_servers(profile_dir):
    servers = []
    for path in patch_files(profile_dir):
        doc = load_yaml(path)
        for entry in iter_plugin_entries(doc):
            if entry.get("name") != MCP_PLUGIN:
                continue
            cfg = entry.get("config") or {}
            name = cfg.get("serverName") or entry.get("id")
            if not name:
                continue
            servers.append({
                "name": name,
                "transport": cfg.get("transport", "stdio"),
                "command": cfg.get("command"),
                "args": [str(a) for a in (cfg.get("args") or [])],
                "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
                "cwd": cfg.get("cwd"),
                "url": cfg.get("url"),
                "headers": {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()},
                "source": path,
            })
    # 同名取最后一份（后加载的 patch 覆盖）
    merged = {}
    for s in servers:
        merged[s["name"]] = s
    return sorted(merged.values(), key=lambda s: s["name"])


def looks_like_path(s):
    if not isinstance(s, str):
        return False
    if len(s) < 4 or s.startswith(("-", "http://", "https://")):
        return False
    return ("/" in s or "\\" in s) and s.lower().endswith(PATH_ARG_EXT)


def static_checks(srv):
    issues = []
    remote = (srv.get("transport") or "").lower() in ("streamable-http", "http", "sse")
    if remote:
        url = srv.get("url") or ""
        if not url.startswith(("http://", "https://")):
            issues.append(("fail", "bad-url", "transport=%s 但 url 缺失/不是 http(s)" % srv["transport"]))
        for k, v in (srv.get("headers") or {}).items():
            if str(v).strip() in ("", "None", "null"):
                issues.append(("warn", "header-empty",
                               "header %s 是空值（环境变量没配？）" % k))
        return issues

    cmd = srv["command"]
    if not cmd:
        issues.append(("fail", "no-command", "没有 command，无法启动"))
    else:
        if os.path.isabs(cmd):
            if not os.path.exists(cmd):
                issues.append(("fail", "command-missing", "command 路径不存在：%s" % cmd))
        elif shutil.which(cmd) is None:
            issues.append(("fail", "command-not-on-path", "command 不在 PATH 里：%s" % cmd))
    for a in srv["args"]:
        if looks_like_path(a) and os.path.isabs(a) and not os.path.exists(a):
            issues.append(("fail", "arg-path-missing", "args 里的本地路径不存在：%s" % a))
    cwd = srv["cwd"]
    if cwd and not os.path.isdir(cwd):
        issues.append(("warn", "cwd-missing", "cwd 不存在：%s" % cwd))
    for k, v in srv["env"].items():
        if v.strip() == "":
            issues.append(("warn", "env-empty", "env %s 是空值" % k))
        elif any(h in k.upper() for h in SECRET_HINTS) and len(v) < 8:
            issues.append(("warn", "env-short-secret", "env %s 看起来是密钥但过短" % k))
    if srv["transport"] not in ("stdio", "streamable-http", "http", "sse"):
        issues.append(("warn", "unknown-transport", "transport=%s 不是常见值" % srv["transport"]))
    return issues


class LineReader(threading.Thread):
    def __init__(self, stream):
        super().__init__(daemon=True)
        self.stream = stream
        self.lines = []
        self.stopped = False

    def run(self):
        try:
            for line in self.stream:
                if self.stopped:
                    break
                if line.strip():
                    self.lines.append(line.strip())
        except Exception:  # noqa: BLE001
            pass


def probe(srv, timeout=25.0):
    """走一遍 MCP 握手与 tools/list。返回 (ok, detail)。"""
    cmd = srv["command"]
    if cmd and os.path.isabs(cmd) and not os.path.exists(cmd):
        return False, "command 不存在"
    argv = ([cmd] if os.path.isabs(cmd) else [shutil.which(cmd) or cmd]) + srv["args"]
    env = os.environ.copy()
    env.update(srv["env"])
    cwd = srv["cwd"] if srv["cwd"] and os.path.isdir(srv["cwd"]) else None
    started = time.time()
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env,
            bufsize=1,
        )
    except Exception as e:  # noqa: BLE001
        return False, "启动失败：%s" % e
    reader = LineReader(proc.stdout)
    reader.start()

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def wait_for(msg_id, deadline):
        while time.time() < deadline:
            for line in list(reader.lines):
                try:
                    msg = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if msg.get("id") == msg_id:
                    return msg
            time.sleep(0.05)
        return None

    deadline = started + timeout
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "mcp-doctor", "version": "1.0"}}})
        init = wait_for(1, deadline)
        if init is None:
            return False, "initialize 超时（%.0fs）" % timeout
        if "error" in init:
            return False, "initialize 报错：%s" % json.dumps(init["error"], ensure_ascii=False)[:200]
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = wait_for(2, deadline)
        elapsed = int((time.time() - started) * 1000)
        if tools is None:
            return False, "tools/list 超时（%.0fs）" % timeout
        if "error" in tools:
            return False, "tools/list 报错：%s" % json.dumps(tools["error"], ensure_ascii=False)[:200]
        n = len(((tools.get("result") or {}).get("tools") or []))
        server = ((init.get("result") or {}).get("serverInfo") or {}).get("name") or "?"
        return True, {"ms": elapsed, "tools": n, "serverInfo": server}
    finally:
        reader.stopped = True
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def usage_stats(probe_script, dsh_home, audit_pkg):
    if not (probe_script and os.path.isfile(probe_script) and os.path.isdir(audit_pkg)):
        return None
    try:
        out = subprocess.run(["node", probe_script, dsh_home, audit_pkg],
                             capture_output=True, text=True, encoding="utf-8",
                             timeout=300)
        if out.returncode != 0:
            return None
        return json.loads(out.stdout)
    except Exception:  # noqa: BLE001
        return None


def render(servers, checks, probes, usage):
    lines = ["# mcp-doctor 体检报告", ""]
    lines.append("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("- MCP server：%d 个（来自 DSH profile 配置）" % len(servers))
    nfail = sum(1 for v in checks.values() for i in v if i[0] == "fail")
    nwarn = sum(1 for v in checks.values() for i in v if i[0] == "warn")
    lines.append("- 静态问题：失败 %d / 警告 %d" % (nfail, nwarn))
    lines.append("")

    lines.append("## 清单")
    lines.append("")
    lines.append("| server | transport | command | 静态 | 探活 |")
    lines.append("|---|---|---|---|---|")
    for s in servers:
        issues = checks.get(s["name"], [])
        st = "OK" if not issues else "; ".join("%s:%s" % (i[0], i[1]) for i in issues)
        pr = probes.get(s["name"])
        if pr is None:
            prs = "-"
        elif pr[0]:
            prs = "%.0fms / %d 工具" % (pr[1]["ms"], pr[1]["tools"]) if isinstance(pr[1], dict) else "OK"
        else:
            prs = "失败：%s" % pr[1]
        lines.append("| %s | %s | %s | %s | %s |" % (
            s["name"], s["transport"], os.path.basename(str(s["command"] or "")), st, prs))
    lines.append("")

    detail = [(n, i) for n, v in checks.items() for i in v]
    if detail:
        lines.append("## 静态问题明细")
        for n, (lvl, code, msg) in detail:
            lines.append("- `%s` [%s] %s：%s" % (n, lvl, code, msg))
        lines.append("")

    if usage and usage.get("mcp"):
        lines.append("## 使用健康度")
        lines.append("")
        lines.append("| server | 调用 | 成功率 | 均耗时 | p95 | 会话 | 最后使用 |")
        lines.append("|---|---|---|---|---|---|---|")
        for m in usage["mcp"]:
            sr = m.get("successRate")
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                m["name"], m.get("calls", 0),
                "-" if sr is None else "%.0f%%" % (sr * 100),
                "-" if m.get("avgMs") is None else "%.0fms" % m["avgMs"],
                "-" if m.get("p95Ms") is None else "%.0fms" % m["p95Ms"],
                m.get("sessions", 0),
                "%sd前" % m["daysSinceUse"] if m.get("daysSinceUse") is not None else "-"))
        bad = [a for a in usage.get("advice", []) if a["code"].startswith("mcp-")]
        if bad:
            lines.append("")
            lines.append("### 建议")
            for a in bad:
                lines.append("- [%s] %s · %s：%s" % (
                    a["severity"], a["code"], a["subject"], a["detail"]))
        lines.append("")

    if not detail and not (usage and usage.get("mcp")):
        lines.append("没有发现问题。")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsh-home", default=os.environ.get("DSH_HOME", ""))
    ap.add_argument("--probe", action="store_true", help="真的起进程做 MCP 握手")
    ap.add_argument("--only", default="", help="只探活这些 server（逗号分隔）")
    ap.add_argument("--timeout", type=float, default=25.0)
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--no-usage", action="store_true")
    a = ap.parse_args()

    home = a.dsh_home or os.path.join(HOME, ".dsh")
    if not os.path.isdir(home):
        raise SystemExit("找不到 DSH_HOME：%s（用 --dsh-home 指定）" % home)

    profiles = os.path.join(home, "profiles")
    servers = []
    for prof in ("web", "headless"):
        d = os.path.join(profiles, prof)
        if os.path.isdir(d):
            servers += [dict(s, profile=prof) for s in collect_servers(d)]
    if not servers:
        raise SystemExit("没有在任何 profile 的 cordis*.yml 里找到 MCP server 定义")

    checks = {s["name"]: static_checks(s) for s in servers}

    probes = {}
    if a.probe:
        only = {x.strip() for x in a.only.split(",") if x.strip()}
        for s in servers:
            if only and s["name"] not in only:
                continue
            if s["transport"] != "stdio":
                probes[s["name"]] = (True, {"ms": 0, "tools": -1, "serverInfo": "(非 stdio，跳过握手)"})
                continue
            print("probe %s ..." % s["name"], file=sys.stderr, flush=True)
            probes[s["name"]] = probe(s, a.timeout)

    usage = None
    if not a.no_usage:
        probe_script = os.path.join(HOME, ".claude", "skills", "skill-doctor",
                                    "scripts", "usage_probe.mjs")
        audit_pkg = os.path.join(profiles, "web", "node_modules",
                                 "@zhuobichen", "dsh-capability-audit")
        usage = usage_stats(probe_script, home, audit_pkg)

    report = render(servers, checks, probes, usage)
    print(report)
    if a.json_out:
        payload = {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "servers": [{k: v for k, v in s.items() if k != "env"} | {"envKeys": sorted(s["env"])}
                        for s in servers],
            "checks": {n: [{"level": l, "code": c, "message": m} for l, c, m in v]
                       for n, v in checks.items()},
            "probes": {n: ({"ok": p[0], "detail": p[1]}) for n, p in probes.items()},
            "usage": usage,
        }
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    hard = any(i[0] == "fail" for v in checks.values() for i in v)
    hard = hard or any((not p[0]) for p in probes.values())
    return 1 if hard else 0


if __name__ == "__main__":
    sys.exit(main())
