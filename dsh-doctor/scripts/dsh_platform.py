#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dsh-doctor / platform.py —— DSH 平台层体检（只读）。

覆盖 skill-doctor / mcp-doctor 管不到的域：
  D1 安装与版本   本地 dsh 版本 vs npm 最新（离线容忍）
  D2 宿主进程     web 端口是否在听
  D3 配置与密钥   cordis*.yml 明文密钥（red flag）、.bak 沉积、link: 目标存在性
  D4 会话存储     日志首帧规范（DSH 硬要求）、空文件、registry↔磁盘互指
  D5 定时任务     active 任务的 target 会话存在性、prompt 里脚本路径存在性
  D6 磁盘卫生     DSH_HOME 体积分布、巨大会话、过期备份/临时目录

findings 采用 kgraph57/claude-code-doctor 的 schema：
  {title, severity: high|medium|low, effort: low|medium|high,
   detail, recommendation, critical: bool, domain}

用法：
  python platform.py --json out.json        # 检查并输出 JSON
  python platform.py --selftest             # 假 DSH_HOME 自检
  python platform.py --no-net               # 跳过 npm 版本查询
"""
import argparse
import io
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time

try:
    import zstandard
except ImportError:  # pragma: no cover
    zstandard = None

ZSTD_MAGIC = bytes([0x28, 0xB5, 0x2F, 0xFD])
SECRET_KEY_RE = re.compile(r"(key|token|secret|password|passwd|auth|credential)", re.I)
# 键名以 Env 结尾 = 值是环境变量名；值全大写下划线 = 环境变量名形态。都不是密钥本体
ENV_NAME_KEY_RE = re.compile(r"Env$")
ENV_NAME_VAL_RE = re.compile(r"^[A-Z][A-Z0-9_]{3,}$")
SECRET_PREFIX_RE = re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKID[A-Za-z0-9]{10,}|"
                              r"xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})")
PLACEHOLDER_RE = re.compile(r"^(<|\{\{|\$|process\.env|!!js|占位|your[-_]|xxx)", re.I)
YAML_KV_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*(.+?)\s*$")
SCRIPT_PATH_RE = re.compile(r"([A-Za-z]:[\\/][^\s`\"'<>|]+?\.(?:py|ps1|mjs|js|bat))(?![A-Za-z0-9])")


def f(domain, title, severity, detail, recommendation, effort="low", critical=False):
    return {"domain": domain, "title": title, "severity": severity, "effort": effort,
            "detail": detail, "recommendation": recommendation, "critical": critical}


# ---------------------------------------------------------------- D1 版本
def check_version(home, no_net):
    out, note = [], None
    pkg = os.path.join(os.path.dirname(home), "toolchain", "node_modules",
                       "@deepseek-ai", "dsh", "package.json")
    local = None
    if os.path.isfile(pkg):
        try:
            local = json.load(io.open(pkg, encoding="utf-8")).get("version")
        except Exception:  # noqa: BLE001
            pass
    if not local:
        out.append(f("安装与版本", "找不到本地 dsh 版本文件", "medium",
                     "toolchain/node_modules/@deepseek-ai/dsh/package.json 不可读",
                     "确认 DSH_HOME 与 toolchain 的相对位置"))
        return out, "本地版本未知"
    if no_net:
        return out, "本地 %s（未查 npm）" % local
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://registry.npmjs.org/@deepseek-ai%2Fdsh",
            headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode())
        latest = (data.get("dist-tags") or {}).get("latest")
        if latest and latest != local:
            out.append(f("安装与版本", "本地版本落后于 npm 最新", "medium",
                         "本地 %s，npm latest %s" % (local, latest),
                         "评估升级；升级前跑 _preflight 预检", effort="medium"))
        note = "本地 %s · npm %s%s" % (local, latest or "?",
                                       "" if latest == local else "（落后）" if latest else "")
    except Exception:  # noqa: BLE001
        note = "本地 %s · npm 本次未取到（离线容忍）" % local
    return out, note


# ---------------------------------------------------------------- D2 宿主
def check_host(port=3080):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return [], "web host 在听 :%d" % port
    except OSError:
        return [f("宿主进程", "web host 未在监听", "low",
                  "127.0.0.1:%d 连接被拒" % port,
                  "若在跑体检时 DSH 关着属正常；使用统计不受影响")], "host 未运行"


# ---------------------------------------------------------------- D3 配置
def check_config(home):
    out = []
    profiles = os.path.join(home, "profiles")
    for prof in ("web", "headless"):
        pdir = os.path.join(profiles, prof)
        if not os.path.isdir(pdir):
            continue
        baks = [x for x in os.listdir(pdir) if ".bak" in x]
        if len(baks) > 6:
            out.append(f("配置与密钥", "%s profile 备份文件沉积 ×%d" % (prof, len(baks)),
                         "low", "、".join(sorted(baks)[:5]) + "…",
                         "留最近 2 份，其余删除或移入归档"))
        # link: 依赖目标存在性
        pj = os.path.join(pdir, "package.json")
        if os.path.isfile(pj):
            try:
                deps = json.load(io.open(pj, encoding="utf-8")).get("dependencies") or {}
            except Exception:  # noqa: BLE001
                deps = {}
            for name, spec in deps.items():
                if isinstance(spec, str) and spec.startswith("link:"):
                    target = spec[5:]
                    if not os.path.isdir(target):
                        out.append(f("配置与密钥", "link: 依赖目标不存在", "high",
                                     "%s → %s" % (name, target),
                                     "修复路径或移除该依赖，否则 profile 组合会失败"))
        # 明文密钥扫描（只报文件与键名，绝不报值）
        for fn in os.listdir(pdir):
            if not fn.endswith((".yml", ".yaml")):
                continue
            path = os.path.join(pdir, fn)
            try:
                text = io.open(path, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                m = YAML_KV_RE.match(line)
                if not m:
                    continue
                key, val = m.group(1), m.group(2).strip().strip("'\"")
                if not val or PLACEHOLDER_RE.match(val):
                    continue
                # 键名以 Env 结尾或值是全大写变量名形态 → 这是环境变量名，不是密钥本体
                if ENV_NAME_KEY_RE.search(key) or ENV_NAME_VAL_RE.match(val):
                    continue
                hit = None
                if SECRET_KEY_RE.search(key) and len(val) >= 16 and "process.env" not in val:
                    hit = "键名敏感且为字面量"
                elif SECRET_PREFIX_RE.search(val):
                    hit = "值带已知密钥前缀"
                if hit:
                    out.append(f("配置与密钥",
                                 "疑似明文密钥：%s/%s 第 %d 行" % (prof, fn, i),
                                 "high", "键 `%s`（%s）——值不在此显示" % (key, hit),
                                 "改成 `!!js process.env.X` 并把值移入 <DSH_HOME>/.env；"
                                 "若已提交过 git，视为泄露并轮换",
                                 effort="medium", critical=True))
    return out


# ---------------------------------------------------------------- D4 会话
def first_frame_bytes(buf):
    i = buf.find(ZSTD_MAGIC)
    if i < 0:
        return None
    j = buf.find(ZSTD_MAGIC, i + 4)
    return buf[i:j if j > 0 else len(buf)]


def check_sessions(home):
    out = []
    root = os.path.join(home, "sessions")
    stats = {"sessions": 0, "files": 0, "corrupt": 0, "empty": 0, "badframe": 0,
             "subagent": 0, "orphans": 0, "orphan_mb": 0.0, "bytes": 0}
    on_disk = set()
    biggest = []
    headers = {}      # sid -> header（供孤儿判定用）
    if zstandard is None:
        return [f("会话存储", "缺 zstandard，无法校验会话日志", "medium",
                  "python -m pip install zstandard 后重跑", "安装依赖")], stats
    dctx = zstandard.ZstdDecompressor()
    for dirpath, dirnames, filenames in os.walk(root):
        logs = [fn for fn in filenames if fn.endswith(".zstd")]
        if not logs:
            continue
        sid = os.path.basename(dirpath)
        on_disk.add(sid)
        stats["sessions"] += 1
        for fn in logs:
            p = os.path.join(dirpath, fn)
            size = os.path.getsize(p)
            stats["files"] += 1
            stats["bytes"] += size
            biggest.append((size, sid))
            if size == 0:
                stats["empty"] += 1
                out.append(f("会话存储", "空会话日志：%s" % sid, "high", p,
                             "确认无用后删除该目录；有用则从备份恢复"))
                continue
            try:
                # stream_reader 默认停在帧边界，且支持无 content-size 的流式帧
                # （DSH 核心写的帧没有 content size，一次性 decompress 会报错）
                with open(p, "rb") as fh:
                    reader = dctx.stream_reader(fh)
                    text = reader.read(65536).decode("utf-8", "replace")
                lines = [x for x in text.splitlines() if x.strip()]
                if len(lines) != 1:
                    stats["badframe"] += 1
                    out.append(f("会话存储", "首帧不是单独 header 行：%s" % sid, "high",
                                 "首帧含 %d 行——DSH 读取路径会判 corrupt 拒载"
                                 "（dsh-session-persistence-jsonl 的 assertIndependentHeaderFrame）"
                                 % len(lines),
                                 "用 reframe 重排帧（header 单独一帧、带校验和）；"
                                 "若该会话也没登记在任何 workspace，重排后还要登记才会显示"))
                    continue
                hdr = json.loads(lines[0])
                if hdr.get("type") != "session":
                    stats["corrupt"] += 1
                    out.append(f("会话存储", "header 类型异常：%s" % sid, "high",
                                 "type=%r" % hdr.get("type"), "从备份恢复或删除"))
                    continue
                headers[sid] = hdr
            except Exception as e:  # noqa: BLE001
                stats["corrupt"] += 1
                out.append(f("会话存储", "会话日志无法解析：%s" % sid, "high",
                             str(e)[:120], "确认无用后删除；有用则从备份恢复"))
    # registry ↔ 磁盘
    ws_path = os.path.join(home, "storages", "workspace.json")
    registered = set()
    if os.path.isfile(ws_path):
        try:
            ws = json.load(io.open(ws_path, encoding="utf-8"))
            for w in (ws.get("tables", {}).get("workspaces") or {}).values():
                registered.update(w.get("sessionIds") or [])
            registered.update(ws.get("global", {}).get("archivedSessionIds") or [])
        except Exception:  # noqa: BLE001
            out.append(f("会话存储", "workspace.json 解析失败", "high", ws_path,
                         "从最近的 .bak 恢复"))
        dangling = sorted(registered - on_disk)
        if dangling:
            out.append(f("会话存储", "registry 指向 %d 个不存在的会话" % len(dangling),
                         "medium", "、".join(dangling[:5]) + ("…" if len(dangling) > 5 else ""),
                         "从 workspace.json 对应 sessionIds 里移除（host 停止时改）"))

    # 孤儿：磁盘上有、registry 里没有，且**不是子 Agent 会话**
    # （origin=subagent 的子会话 UI 本来就隐藏，不在 workspace.json 里是正常的）
    def is_known(sid):
        return (sid in registered or ("session-" + sid) in registered
                or sid.replace("session-", "") in registered)

    orphan_ids = []
    unparsed = 0
    for sid in sorted(on_disk):
        if is_known(sid):
            continue
        hdr = headers.get(sid)
        if hdr is not None and hdr.get("origin") == "subagent":
            stats["subagent"] += 1
            continue
        if hdr is None:
            unparsed += 1      # 读不出 header：无法确认是否子 Agent，按孤儿报（它另有 high 项）
        orphan_ids.append(sid)
    orphan_bytes = 0
    for dirpath, _dn, filenames in os.walk(root):
        name = os.path.basename(dirpath)
        if name in orphan_ids:
            orphan_bytes += sum(os.path.getsize(os.path.join(dirpath, f))
                                for f in filenames if f.endswith(".zstd"))
    stats["orphans"] = len(orphan_ids)
    stats["orphan_mb"] = round(orphan_bytes / 1048576, 1)
    stats["orphan_unparsed"] = unparsed
    if orphan_ids:
        out.append(f("会话存储", "%d 个孤儿会话（磁盘有、registry 无）" % len(orphan_ids),
                     "low",
                     "%s%s；合计 %.1f MB%s"
                     % ("、".join(orphan_ids[:4]), "…" if len(orphan_ids) > 4 else "",
                        stats["orphan_mb"],
                        "；其中 %d 个日志读不出 header，无法确认是否子 Agent" % unparsed
                        if unparsed else ""),
                     "确认无用后删除目录；想留就登记进 workspace.json（host 停止时改）"))
    biggest.sort(reverse=True)
    for size, sid in biggest[:3]:
        if size > 100 * 1024 * 1024:
            out.append(f("会话存储", "超大会话日志：%s（%.0f MB）" % (sid, size / 1048576),
                         "medium", "打开和投影都会变慢",
                         "考虑归档或用 dsh-session-viewer 导出后清理"))
    return out, stats


# ---------------------------------------------------------------- D5 定时
def check_schedules(home):
    out = []
    p = os.path.join(home, "storages", "schedule.json")
    if not os.path.isfile(p):
        return out, {"tasks": 0}
    try:
        data = json.load(io.open(p, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return [f("定时任务", "schedule.json 解析失败", "high", str(e)[:120],
                  "从备份恢复")], {"tasks": 0}
    tasks = (data.get("tables") or {}).get("tasks") or {}
    n_active = 0
    sess_root = os.path.join(home, "sessions")
    disk_ids = set()
    for dirpath, dirnames, _files in os.walk(sess_root):
        for d in dirnames:
            if d.startswith("session-"):
                disk_ids.add(d)
    for entry in tasks.values():
        rec = entry.get("record") or {}
        status = entry.get("status")
        title = rec.get("title") or rec.get("id", "?")
        if status != "active":
            continue
        n_active += 1
        target = rec.get("target") or {}
        tid = target.get("sessionId")
        if target.get("kind") == "session" and tid and tid not in disk_ids:
            out.append(f("定时任务", "僵尸任务：「%s」的目标会话不存在" % title, "high",
                         "target=%s" % tid,
                         "改成 this_session/new_once，或删掉该任务"))
        prompt = rec.get("prompt") or ""
        for sp in set(SCRIPT_PATH_RE.findall(prompt)):
            if "<" in sp or ">" in sp:
                continue
            if not os.path.isfile(sp):
                out.append(f("定时任务", "任务「%s」引用的脚本不存在" % title, "medium",
                             sp, "修 prompt 里的路径，或恢复脚本"))
    return out, {"tasks": len(tasks), "active": n_active}


# ---------------------------------------------------------------- D6 磁盘
def dir_size(path, cap_bytes=None):
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass
            if cap_bytes and total > cap_bytes:
                return total
    return total


def check_disk(home):
    out = []
    sizes = {}
    for sub in ("sessions", "storages", "plugins", "cache", "attachments"):
        p = os.path.join(home, sub)
        if os.path.isdir(p):
            sizes[sub] = dir_size(p)
    total = sum(sizes.values())
    if sizes.get("sessions", 0) > 5 * 1024 ** 3:
        out.append(f("磁盘卫生", "sessions 目录超过 5 GB", "medium",
                     "%.1f GB" % (sizes["sessions"] / 1024 ** 3),
                     "按 dsh-session-viewer 盘点，归档或删除巨大会话"))
    # 过期备份/临时目录（home 内与 home 上级 dsh/ 下）
    now = time.time()
    for base in (home, os.path.dirname(home)):
        if not os.path.isdir(base):
            continue
        for name in os.listdir(base):
            if not re.match(r"^_?(migrate_)?backup|^_backup|migrate_backup", name):
                continue
            p = os.path.join(base, name)
            if not os.path.isdir(p):
                continue
            age = (now - os.path.getmtime(p)) / 86400
            if age > 14:
                out.append(f("磁盘卫生", "备份目录已放 %d 天：%s" % (age, name), "low",
                             p, "确认无需回滚后删除"))
    return out, {"total_mb": total // (1024 * 1024),
                 **{k: round(v / 1048576) for k, v in sizes.items()}}


# ---------------------------------------------------------------- 汇总
def run_all(home, no_net=False, port=3080):
    findings = []
    notes = {}
    v, notes["version"] = check_version(home, no_net)
    findings += v
    h, notes["host"] = check_host(port)
    findings += h
    findings += check_config(home)
    s, stats = check_sessions(home)
    findings += s
    notes["sessions"] = stats
    sc, tstats = check_schedules(home)
    findings += sc
    notes["schedules"] = tstats
    d, dsizes = check_disk(home)
    findings += d
    notes["disk_mb"] = dsizes
    return findings, notes


# ---------------------------------------------------------------- selftest
def _mk_tmp():
    """找一个可写的临时目录。

    不能直接 tempfile.mkdtemp()：在带写白名单的沙箱里（DSH 自己的 bash 工具、
    某些企业策略）系统 TEMP 目录一律 Permission denied，selftest 会因此
    报「找不到临时目录」而被误判成 FAIL。所以依次退到 DSH_HOME、cwd。
    """
    bases = []
    try:
        bases.append(tempfile.gettempdir())
    except Exception:
        pass
    home = os.environ.get("DSH_HOME")
    if home:
        bases.append(home)
    bases.append(os.getcwd())
    errs = []
    for base in bases:
        try:
            return tempfile.mkdtemp(prefix="dsh-doctor-selftest-", dir=base)
        except Exception as e:
            errs.append("%s -> %s" % (base, e))
    raise SystemExit("selftest 找不到可写临时目录：\n  " + "\n  ".join(errs))


def selftest():
    tmp = _mk_tmp()
    home = os.path.join(tmp, "dsh", "home")
    tool_pkg = os.path.join(tmp, "dsh", "toolchain", "node_modules",
                            "@deepseek-ai", "dsh")
    os.makedirs(tool_pkg)
    with open(os.path.join(tool_pkg, "package.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": "9.9.9-test"}, fh)
    prof = os.path.join(home, "profiles", "web")
    os.makedirs(prof)
    with open(os.path.join(prof, "package.json"), "w", encoding="utf-8") as fh:
        json.dump({"dependencies": {"@local/gone": "link:D:/definitely/not/here"}}, fh)
    with open(os.path.join(prof, "cordis.yml"), "w", encoding="utf-8") as fh:
        fh.write("- id: x\n  config:\n    apiKey: sk-TESTTESTTESTTESTTESTTEST123\n"
                 # 负样本：环境变量名引用，不是密钥本体，不许报
                 "    secretIdEnv: TENCENTCLOUD_SECRET_ID\n"
                 "    apiKeyEnv: NEWAPI_DEEPSEEK_API_KEY\n")
    for i in range(7):
        open(os.path.join(prof, "cordis.yml.bak-%d" % i), "w").close()
    # 会话：1 正常（首帧单行）、1 坏（首帧多行）、1 空、1 子 Agent（不该算孤儿）
    sess = os.path.join(home, "sessions", "--cwd--")
    good = os.path.join(sess, "session-good")
    bad = os.path.join(sess, "session-bad")
    empty = os.path.join(sess, "session-empty")
    child = os.path.join(sess, "0a1b2c3d-4e5f-6789-abcd-ef0123456789")
    for d in (good, bad, empty, child):
        os.makedirs(d)
    cctx = zstandard.ZstdCompressor(write_checksum=True)
    hdr = json.dumps({"type": "session", "version": 4, "id": "session-good",
                      "cwd": tmp}) + "\n"
    ev = json.dumps({"type": "turn/start", "seq": 0, "data": {"turn": 1}}) + "\n"
    with open(os.path.join(good, "session.v4.jsonl.zstd"), "wb") as fh:
        fh.write(cctx.compress(hdr.encode()) + cctx.compress(ev.encode()))
    with open(os.path.join(bad, "session.v4.jsonl.zstd"), "wb") as fh:
        fh.write(cctx.compress((hdr + ev).encode()))
    open(os.path.join(empty, "session.v4.jsonl.zstd"), "wb").close()
    child_hdr = json.dumps({
        "type": "session", "version": 4,
        "id": "0a1b2c3d-4e5f-6789-abcd-ef0123456789", "cwd": tmp,
        "origin": "subagent", "parentSession": "session-good",
        "delegationDepth": 1, "isSeeded": False}) + "\n"
    with open(os.path.join(child, "session.v4.jsonl.zstd"), "wb") as fh:
        fh.write(cctx.compress(child_hdr.encode()) + cctx.compress(ev.encode()))
    # registry：good 在册、ghost 悬挂（测 dangling）、子 Agent 不在册（测不该算孤儿）
    os.makedirs(os.path.join(home, "storages"))
    with open(os.path.join(home, "storages", "workspace.json"), "w", encoding="utf-8") as fh:
        json.dump({"global": {"archivedSessionIds": []},
                   "tables": {"workspaces": {"w1": {
                       "sessionIds": ["session-good", "session-ghost"]}}}}, fh)
    # 定时任务：僵尸 target + 引用缺失脚本 + 负样本（存在的 package.json 不许误报）
    real_json = os.path.join(tool_pkg, "package.json")
    with open(os.path.join(home, "storages", "schedule.json"), "w", encoding="utf-8") as fh:
        json.dump({"tables": {"tasks": {"t1": {
            "status": "active",
            "record": {"id": "s1", "title": "僵尸测试", "prompt":
                       "跑 C:/no/such/script.py 谢谢，版本看 %s" % real_json.replace("\\", "/"),
                       "target": {"kind": "session", "sessionId": "session-ghost"}}}}}}, fh)

    findings, notes = run_all(home, no_net=True)
    codes = {(x["domain"], x["title"].split("：")[0]) for x in findings}
    titles = " | ".join(x["title"] for x in findings)
    details = " | ".join(str(x.get("detail", "")) for x in findings)
    expect = ["明文密钥", "link: 依赖目标不存在", "首帧不是单独 header 行",
              "空会话日志", "registry 指向", "僵尸任务", "引用的脚本不存在",
              "备份文件沉积"]
    missed = [e for e in expect if e not in titles]
    crit = [x["title"] for x in findings if x.get("critical")]
    # 负样本：环境变量名与 .json 路径不许被当成密钥/缺失脚本
    false_pos = []
    if "TENCENTCLOUD_SECRET_ID" in details or "NEWAPI_DEEPSEEK" in details:
        false_pos.append("环境变量名被当成密钥")
    if "package.js" in titles + details:
        false_pos.append("package.json 被截成 package.js")
    if len(crit) != 1:
        false_pos.append("critical 应恰好 1 条（真密钥），实际 %d" % len(crit))
    # 子 Agent 会话不在 registry 是正常的，不许算成孤儿
    st = notes.get("sessions") or {}
    if st.get("subagent") != 1:
        false_pos.append("子 Agent 会话应识别为 1 个，实际 %s" % st.get("subagent"))
    # 本样本里 session-bad / session-empty 没登记 → 应算 2 个孤儿
    if st.get("orphans") != 2:
        false_pos.append("孤儿应为 2（bad+empty），实际 %s" % st.get("orphans"))
    if "0a1b2c3d" in titles + details:
        false_pos.append("子 Agent id 出现在 finding 里")
    print("自检 findings: %d 条" % len(findings))
    print("critical:", crit)
    print("sessions:", {k: st.get(k) for k in ("sessions", "files", "subagent", "orphans")})
    print("应检出未检出:", missed or "无")
    print("误报:", false_pos or "无")
    good_ok = not any("session-good" in (x.get("detail") or "") + x["title"]
                      for x in findings)
    print("正常会话未被误报:", good_ok)
    ok = not missed and not false_pos and good_ok
    print("结果:", "PASS" if ok else "FAIL")
    if not ok:
        for x in findings:
            print("  ", x["severity"], x["title"])
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


def _count_sessions(home):
    """数一份 home 里的会话日志。老安装叫 session.jsonl.zstd，新的是
    session.v4.jsonl.zstd —— 两种都要数，否则「哪份是真在用的」会判错。"""
    root = os.path.join(home, "sessions")
    n = 0
    for _dirpath, _dirnames, filenames in os.walk(root):
        n += sum(1 for fn in filenames if fn.endswith(".jsonl.zstd"))
    return n


def _newest_session_age_days(home):
    """返回 (最近一份会话日志多少天前写过, 有几份)。没有会话日志返回 (None, 0)。"""
    root = os.path.join(home, "sessions")
    newest, n = 0.0, 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if not fn.endswith(".jsonl.zstd"):
                continue
            n += 1
            try:
                newest = max(newest, os.path.getmtime(os.path.join(dirpath, fn)))
            except OSError:
                pass
    if not n:
        return None, 0
    return (time.time() - newest) / 86400.0, n


def resolve_home(explicit):
    """返回 (选中的 home, [(home, 会话数, 是否选中)])。

    没给 --dsh-home 也没有 $DSH_HOME 时不能闷头用 ~/.dsh：机器上可能并存多份
    home（旧安装、别的 toolchain），审错了对象整个报告就是假的。所以把所有候选
    都列出来，选会话最多的那份，并在报告里写明选的是哪个、还有哪些没审。
    """
    if explicit:
        return explicit, []
    cands = []
    for p in (os.path.join(os.path.expanduser("~"), ".dsh"),
              os.path.join(os.path.expanduser("~"), ".dsh-cc")):
        if os.path.isdir(p) and p not in [c[0] for c in cands]:
            cands.append((p, _count_sessions(p)))
    if not cands:
        return os.path.join(os.path.expanduser("~"), ".dsh"), []
    cands.sort(key=lambda x: -x[1])
    chosen = cands[0][0]
    return chosen, [(p, n, p == chosen) for p, n in cands]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsh-home", default=os.environ.get("DSH_HOME", ""))
    ap.add_argument("--port", type=int, default=3080)
    ap.add_argument("--no-net", action="store_true")
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    home, cands = resolve_home(a.dsh_home)
    if not os.path.isdir(home):
        raise SystemExit("找不到 DSH_HOME: %s" % home)
    findings, notes = run_all(home, a.no_net, a.port)
    notes["dsh_home"] = home
    if len(cands) > 1:
        skipped = ["%s（%d 个会话）" % (p, n) for p, n, on in cands if not on]
        findings.append({
            "title": "机器上有 %d 份 DSH_HOME，本次只审了会话最多的那份" % len(cands),
            "severity": "low",
            "detail": "本次审计：%s\n未审：%s" % (home, "；".join(skipped)),
            "recommendation": "如果是旧安装遗留，确认无用后删掉；想每次都审固定那份，"
                              "设置环境变量 DSH_HOME 或用 --dsh-home 指定",
            "domain": "会话存储",
        })
    # 自动选到的 home 如果很久没写过会话，很可能不是正在用的那份（真实 home 在
    # 别的盘/别的目录时，上面的候选列表根本发现不了它）——这时候必须说出来，
    # 否则整份报告审的是历史尸体。
    if not (a.dsh_home or os.environ.get("DSH_HOME")):
        age, n = _newest_session_age_days(home)
        notes["dsh_home_newest_session_days"] = "%.1f" % age if age is not None else "无会话"
        if age is not None and age > 7:
            findings.append({
                "title": "自动选中的 DSH_HOME 已 %d 天没有新会话，可能不是正在用的那份" % int(age),
                "severity": "medium",
                "detail": "本次审计：%s（%d 份会话，最近写入 %.1f 天前）\n"
                          "没有显式指定 --dsh-home、也没有 $DSH_HOME，只能靠候选目录猜；"
                          "真实 home 若在别的路径，本次结论不适用于它。" % (home, n, age),
                "recommendation": "显式设 DSH_HOME（或 --dsh-home）指向正在运行的 home 再跑一次",
                "domain": "会话存储",
            })
    print("# dsh-doctor 平台体检")
    print("- 时间:", time.strftime("%Y-%m-%d %H:%M:%S"))
    for k, v in notes.items():
        print("- %s: %s" % (k, v))
    sev = {"high": 0, "medium": 0, "low": 0}
    for x in findings:
        sev[x["severity"]] += 1
    print("- findings: high %d / medium %d / low %d（critical %d）" % (
        sev["high"], sev["medium"], sev["low"],
        sum(1 for x in findings if x.get("critical"))))
    for x in findings:
        flag = " [RED FLAG]" if x.get("critical") else ""
        print("- [%s]%s %s —— %s" % (x["severity"], flag, x["title"], x["recommendation"]))
    if a.json_out:
        with io.open(a.json_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "notes": notes, "findings": findings}, fh,
                      ensure_ascii=False, indent=2, default=str)
    return 1 if any(x["severity"] == "high" or x.get("critical") for x in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
