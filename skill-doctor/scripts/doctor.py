#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-doctor —— 本机 skill 的结构体检 + 使用健康度。

设计原则：
  * 每条检查都要能被 --selftest 里的假故障样本触发；正常样本不许误报
  * 只读，不改任何 skill
  * 退出码可挂定时任务；--baseline 做周与周之间的 diff

用法：
  python doctor.py                        # 全量（结构 + 使用统计）
  python doctor.py --no-usage             # 只做结构检查，秒出
  python doctor.py --selftest             # 自检：假故障样本 + 不该误报的样本
  python doctor.py --baseline last.json   # 与上次快照对比
  python doctor.py --fail-on warn         # 有警告也返回非 0
  python doctor.py --json out.json
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HOME = os.path.expanduser("~")
DEFAULT_ROOTS = [
    os.path.join(HOME, ".claude", "skills"),
    os.path.join(HOME, ".agents", "skills"),
]
INDEX_MD = os.path.join(HOME, ".claude", "skills", "INDEX.md")

NAME_STRICT = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
FM_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", re.S)
MD_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
BACKTICK_PATH_RE = re.compile(r"`((?:scripts|references|templates|assets|docs|src)/[A-Za-z0-9._\-/]+)`")
PLACEHOLDER_RE = re.compile(r"(?i)(xxx|yyy|\.\.\.|<|>|\{|\}|'|\"|，|、)")
REAL_PATH_RE = re.compile(r"^(?:scripts|references|templates|assets|docs|src)/[\w.\-/]+\.[A-Za-z0-9]+$")
FENCE_RE = re.compile(r"```.*?```", re.S)
TRIGGER_CUES = ("当用户", "触发词", "时使用", "用于", "适用", "use when", "use this", "use for", "when the user")

SEVERITY = {
    "missing-skill-md": "fail",
    "no-frontmatter": "fail",
    "no-name": "fail",
    "no-description": "fail",
    "catalog-unparsable": "fail",
    "name-mismatch": "warn",
    "name-charset": "info",
    "name-too-long": "warn",
    "desc-short": "warn",
    "desc-long": "warn",
    "desc-no-trigger": "warn",
    "desc-no-chinese": "info",
    "duplicate-name": "warn",
    "desc-similar": "warn",
    "missing-ref": "warn",
    "index-missing": "warn",
    "index-stale": "warn",
    "catalog-missing": "warn",
    "catalog-stale": "warn",
    "catalog-path": "warn",
    "catalog-ui": "warn",
    "same-skill-two-roots": "info",
}


def parse_frontmatter(text):
    """优先 PyYAML（正确处理 | > 引号 嵌套），失败退回手写解析。"""
    m = FM_RE.match(text)
    if not m:
        return None
    raw = m.group(1)
    try:
        import yaml  # noqa: PLC0415

        data = yaml.safe_load(raw)
        if isinstance(data, dict):
            return dict(data)
    except Exception:  # noqa: BLE001
        pass
    out, key, buf = {}, None, []
    for line in raw.splitlines():
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and key:
            buf.append(line.strip())
            continue
        mm = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if mm:
            if key and buf:
                out[key] = " ".join(buf)
            key, val = mm.group(1), mm.group(2).strip()
            buf = [] if val in ("", ">", "|", ">-", "|-") else [val]
        elif key:
            buf.append(line.strip())
    if key and buf:
        out[key] = " ".join(buf)
    return out


def load_skills(roots):
    skills = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            p = os.path.join(root, entry)
            if not os.path.isdir(p):
                continue
            md = os.path.join(p, "SKILL.md")
            text = ""
            if os.path.isfile(md):
                with open(md, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            skills.append({
                "dir": entry,
                "path": p,
                "root": root,
                "has_md": bool(text),
                "text": text,
                "fm": parse_frontmatter(text) if text else None,
            })
    return skills


def issue(code, who, msg):
    return (SEVERITY.get(code, "warn"), code, who, msg)


def check_structure(skills):
    out = []
    for s in skills:
        fm = s["fm"]
        if not s["has_md"]:
            out.append(issue("missing-skill-md", s["dir"], "目录里没有 SKILL.md"))
            continue
        if fm is None:
            out.append(issue("no-frontmatter", s["dir"], "SKILL.md 没有可解析的 YAML frontmatter"))
            continue
        name = str(fm.get("name") or "")
        desc = str(fm.get("description") or "")
        if not name:
            out.append(issue("no-name", s["dir"], "frontmatter 缺 name"))
        else:
            if name != s["dir"]:
                out.append(issue("name-mismatch", s["dir"], "name=%r 与目录名不一致" % name))
            if not NAME_STRICT.match(name):
                out.append(issue("name-charset", s["dir"],
                                 "name 不符合 kebab-case 规范：%r（不影响加载，只是规范）" % name))
            if len(name) > 64:
                out.append(issue("name-too-long", s["dir"], "name 超过 64 字符"))
        if not desc:
            out.append(issue("no-description", s["dir"], "frontmatter 缺 description"))
        else:
            if len(desc) < 40:
                out.append(issue("desc-short", s["dir"], "description 只有 %d 字符" % len(desc)))
            if len(desc) > 1024:
                out.append(issue("desc-long", s["dir"],
                                 "description 有 %d 字符（规范上限 1024，且每轮都占上下文）" % len(desc)))
            low = desc.lower()
            if len(desc) >= 20 and not any(c in desc or c in low for c in TRIGGER_CUES):
                out.append(issue("desc-no-trigger", s["dir"],
                                 "description 没有「何时使用」线索（当用户…/Use when…），可能匹配不到"))
            if not re.search(r"[\u4e00-\u9fff]", desc):
                out.append(issue("desc-no-chinese", s["dir"],
                                 "description 无中文（若只面向英文场景可忽略）"))
    return out


def _shingles(text, n=3):
    t = re.sub(r"\s+", "", text.lower())
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}


def check_duplicates(skills):
    out = []
    by_real = {}
    for s in skills:
        try:
            real = os.path.realpath(s["path"])
        except OSError:
            real = s["path"]
        by_real.setdefault(real, []).append(s)
    uniq = []
    for group in by_real.values():
        uniq.append(group[0])
        roots = sorted({g["root"] for g in group})
        if len(roots) > 1:
            out.append(issue("same-skill-two-roots", group[0]["dir"],
                             "同一目录被多个技能根共享（%s），不会重复占上下文" % ", ".join(roots)))
    seen = {}
    for s in uniq:
        key = str((s["fm"] or {}).get("name") or s["dir"]).lower()
        seen.setdefault(key, []).append(s["dir"])
    for name, dirs in seen.items():
        if len(dirs) > 1:
            out.append(issue("duplicate-name", name, "同名但不同目录：%s" % ", ".join(dirs)))
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            a = str((uniq[i]["fm"] or {}).get("description") or "")
            b = str((uniq[j]["fm"] or {}).get("description") or "")
            if len(a) < 40 or len(b) < 40:
                continue
            sa, sb = _shingles(a), _shingles(b)
            jac = len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0
            ratio = difflib.SequenceMatcher(None, a[:600], b[:600]).ratio()
            score = max(jac, ratio)
            if score > 0.85:
                out.append(issue("desc-similar", uniq[i]["dir"],
                                 "与 %s 描述重合 %.2f（3-gram %.2f / 字符 %.2f）"
                                 % (uniq[j]["dir"], score, jac, ratio)))
    return out, uniq


def check_links(skills):
    """只查真文件引用。不查 Obsidian 双链 / ../ 外部路径 / 占位符 / 代码块里的数组。

    误报教训（都进 selftest）：
      * `[[主题名]]` 是 vault 双链；`[['a','b']]` 是 JS 数组
      * `` `references/xxx.md` `` 是文档占位示例
      * `../Categories/分类` 在 skill 目录之外，无法判定
    """
    out = []
    for s in skills:
        text = s["text"]
        if not text:
            continue
        body = FENCE_RE.sub("", text)
        targets = set()
        for t in MD_LINK_RE.findall(body):
            if t.startswith(("http://", "https://", "mailto:", "#")):
                continue
            targets.add(t.split("#")[0].strip())
        targets.update(t.strip() for t in BACKTICK_PATH_RE.findall(body))
        for t in sorted(x for x in targets if x):
            if t.startswith("../") or t.startswith("..\\"):
                continue
            if PLACEHOLDER_RE.search(t):
                continue
            norm = t.replace("\\", "/")
            if "/" in norm and not REAL_PATH_RE.match(norm):
                continue
            if not os.path.exists(os.path.normpath(os.path.join(s["path"], norm))):
                out.append(issue("missing-ref", s["dir"], "指向不存在的文件：%s" % t))
    return out


def check_indexes(skills, index_md=INDEX_MD):
    out = []
    names = {s["dir"] for s in skills}
    if os.path.isfile(index_md):
        with open(index_md, encoding="utf-8", errors="replace") as fh:
            idx = fh.read()
        listed = {m.strip() for m in re.findall(r"\[\[([^\]]+)\]\]", idx)}
        for n in sorted(names - listed):
            out.append(issue("index-missing", n, "已安装但没登记进 INDEX.md"))
        for n in sorted(listed - names):
            out.append(issue("index-stale", n, "INDEX.md 登记了但目录不存在"))
    return out


def check_repo(repo):
    out = []
    cat = os.path.join(repo, "skill-catalog.json")
    if not os.path.isfile(cat):
        return out
    try:
        with open(cat, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:  # noqa: BLE001
        return [issue("catalog-unparsable", repo, "skill-catalog.json 解析失败: %s" % e)]
    dirs = {d for d in os.listdir(repo) if os.path.isfile(os.path.join(repo, d, "SKILL.md"))}
    entries = {s.get("name") for s in data.get("skills", [])}
    index_only = {s.get("name") for s in data.get("index_only", [])}
    for n in sorted(dirs - entries - index_only):
        out.append(issue("catalog-missing", n, "仓库里有目录但 catalog 没登记"))
    for n in sorted(entries - dirs):
        out.append(issue("catalog-stale", n, "catalog 登记了但仓库里没有目录"))
    for s in data.get("skills", []):
        p = os.path.join(repo, str(s.get("path") or "").rstrip("/"))
        if s.get("path") and not os.path.isdir(p):
            out.append(issue("catalog-path", s["name"], "path 指向不存在的目录"))
            continue
        ui = s.get("ui_metadata")
        if ui and not os.path.isfile(os.path.join(p, ui)):
            out.append(issue("catalog-ui", s["name"], "ui_metadata 指向不存在的文件"))
    return out


def usage_report(dsh_home, audit_pkg):
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage_probe.mjs")
    if not (os.path.isfile(script) and os.path.isdir(audit_pkg)):
        return {"error": "缺少 usage_probe.mjs 或审计插件（%s）" % audit_pkg}
    try:
        res = subprocess.run(["node", script, dsh_home, audit_pkg],
                             capture_output=True, text=True, encoding="utf-8", timeout=600)
        if res.returncode != 0:
            return {"error": (res.stderr or "")[-500:]}
        return json.loads(res.stdout)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def issue_keys(issues):
    return {"%s|%s|%s" % (c, w, m) for _l, c, w, m in issues}


def diff_baseline(current, baseline_path):
    try:
        with open(baseline_path, encoding="utf-8") as fh:
            old = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    old_keys = {i["key"] for i in old.get("issues", [])}
    new_keys = issue_keys(current)
    return {"added": sorted(new_keys - old_keys), "fixed": sorted(old_keys - new_keys),
            "at": old.get("generatedAt")}


def render(skills, issues, usage, repo_label, delta):
    fails = [i for i in issues if i[0] == "fail"]
    warns = [i for i in issues if i[0] == "warn"]
    infos = [i for i in issues if i[0] == "info"]
    L = ["# skill-doctor 体检报告", ""]
    L.append("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    L.append("- 扫描：%d 个 skill（%s）" % (len(skills), ", ".join(sorted({s["root"] for s in skills}))))
    L.append("- 结论：**失败 %d / 警告 %d / 提示 %d**%s" % (
        len(fails), len(warns), len(infos), "" if repo_label else "（未检查仓库索引）"))
    counts = {}
    for lvl, code, _w, _m in issues:
        if lvl in ("fail", "warn"):
            counts[code] = counts.get(code, 0) + 1
    if counts:
        L.append("- 按类型：%s" % "，".join(
            "%s×%d" % (c, n) for c, n in sorted(counts.items(), key=lambda kv: -kv[1])))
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
    for title, group in (("失败（会直接影响可用性）", fails), ("警告", warns), ("提示", infos)):
        if not group:
            continue
        L.append("## %s" % title)
        for _l, code, who, msg in group:
            L.append("- `%s` %s：%s" % (who, code, msg))
        L.append("")
    if usage:
        if usage.get("error"):
            L.append("## 使用健康度")
            L.append("")
            L.append("统计失败（不影响结构检查）：%s" % usage["error"])
        else:
            L.append("## 使用健康度（DSH 会话日志）")
            L.append("")
            L.append("| skill | 机会 | 触发 | 触发率 | 调用 | 判定 |")
            L.append("|---|---|---|---|---|---|")
            rows = usage.get("skills") or []
            for s in sorted(rows, key=lambda x: (x.get("triggerRate") is None, x.get("triggerRate") or 0))[:45]:
                rate = s.get("triggerRate")
                if not s.get("installed", True):
                    verdict = "未安装"
                elif not s.get("calls"):
                    verdict = "从未触发"
                elif rate is not None and rate < 0.3:
                    verdict = "漏触发"
                else:
                    verdict = "正常"
                L.append("| %s | %s | %s | %s | %s | %s |" % (
                    s.get("name"), s.get("opportunities", 0), s.get("triggered", 0),
                    "-" if rate is None else "%.0f%%" % (rate * 100), s.get("calls", 0), verdict))
            adv = [a for a in (usage.get("advice") or []) if a.get("code", "").startswith("skill-")]
            if adv:
                L.append("")
                L.append("### 建议")
                for a in adv[:15]:
                    L.append("- [%s] %s · %s：%s" % (a["severity"], a["code"], a["subject"], a["detail"]))
    if not issues:
        L.append("没有发现问题。")
    return "\n".join(L) + "\n"


GOOD = """---
name: good-skill
description: 当用户要测试体检工具时使用。这是人造的、完全合规的样本 skill，用来验证正常样本不会被误报。
---

# good

见 `scripts/run.py`。
"""


def selftest():
    tmp = tempfile.mkdtemp(prefix="skill-doctor-selftest-")
    root = os.path.join(tmp, "skills")
    os.makedirs(root)
    idx = os.path.join(tmp, "INDEX.md")

    def mk(name, body, files=()):
        d = os.path.join(root, name)
        os.makedirs(d, exist_ok=True)
        if body is not None:
            with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write(body)
        for rel in files:
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", encoding="utf-8").close()

    mk("good-skill", GOOD, ["scripts/run.py"])
    mk("no-md", None)
    mk("no-frontmatter", "# 没有 frontmatter\n")
    mk("name-mismatch", "---\nname: other-name\ndescription: 当用户做某事时使用，这段描述足够长以通过长度检查，就是为了测目录名不一致。\n---\n")
    mk("no-desc", "---\nname: no-desc\n---\n")
    mk("short-desc", "---\nname: short-desc\ndescription: 太短\n---\n")
    mk("dup-a", "---\nname: dup-a\ndescription: 当用户要处理浮点数精度问题时使用，先算误差再决定是否重算，这套流程覆盖了完整判定链路。\n---\n")
    mk("dup-b", "---\nname: dup-a\ndescription: 当用户要处理浮点数精度问题时使用，先算误差再决定是否重算，这套流程覆盖了完整判定链路。\n---\n")
    mk("bad-link", "---\nname: bad-link\ndescription: 当用户要验证死链检查时使用，这个样本故意指向一个不存在的脚本以触发 missing-ref 检查项。\n---\n\n见 `scripts/nope.py`。\n")
    mk("no-trigger", "---\nname: no-trigger\ndescription: 浮点数误差分析工具，覆盖判定链路与重算策略，提供完整的误差评估与结果输出流程说明。\n---\n")
    mk("no-false-link", """---
name: no-false-link
description: 当用户要验证「不该误报」时使用，这个样本里塞满了形似路径但并非文件引用的东西，包括双链、JS 数组与占位符。
---

正常引用：`scripts/run.py`
Obsidian 双链：[[主题名]] [[笔记1]] [[相关笔记2]]
外部路径：[分类](../Categories/分类) `../原始文档/xxx.md`
占位示例：`references/xxx.md` `<path/to/file.md>`

```js
var pairs = [['旧文本','新文本'], ['旧2','新2']];
```
""", ["scripts/run.py"])

    with open(idx, "w", encoding="utf-8") as fh:
        fh.write("- [[good-skill]]\n- [[no-false-link]]\n- [[gone-skill]]\n")

    skills = load_skills([root])
    issues = check_structure(skills)
    dup, uniq = check_duplicates(skills)
    issues += dup
    issues += check_links(uniq)
    issues += check_indexes(uniq, idx)

    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    for d in ("good-skill", "orphan-skill"):
        os.makedirs(os.path.join(repo, d), exist_ok=True)
        with open(os.path.join(repo, d, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(GOOD if d == "good-skill" else GOOD.replace("good-skill", "orphan-skill"))
    with open(os.path.join(repo, "skill-catalog.json"), "w", encoding="utf-8") as fh:
        json.dump({"skills": [{"name": "good-skill", "path": "good-skill/"},
                              {"name": "ghost", "path": "ghost/"}]}, fh)
    issues += check_repo(repo)

    expected = {
        "missing-skill-md", "no-frontmatter", "name-mismatch", "no-description",
        "desc-short", "duplicate-name", "desc-similar", "missing-ref",
        "desc-no-trigger", "index-stale", "catalog-missing", "catalog-stale", "catalog-path",
    }
    got = {c for _l, c, _w, _m in issues}
    missed = sorted(expected - got)
    false_pos = [i for i in issues if i[2] in ("good-skill", "no-false-link")]

    print("自检：11 个假样本，检出 %d 条问题" % len(issues))
    print("应检出未检出：%s" % (missed or "无"))
    print("正常样本被误报：%s" % (false_pos or "无"))
    ok = not missed and not false_pos
    print("结果：%s" % ("PASS" if ok else "FAIL"))
    if not ok:
        for i in sorted(issues):
            print("  ", i)
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="*", default=None)
    ap.add_argument("--repo", default="")
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--no-usage", action="store_true")
    ap.add_argument("--dsh-home", default=os.environ.get("DSH_HOME", ""))
    ap.add_argument("--audit-pkg", default="")
    ap.add_argument("--baseline", default="")
    ap.add_argument("--save-baseline", default="")
    ap.add_argument("--fail-on", choices=["fail", "warn", "never"], default="fail")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    skills = load_skills(a.roots or DEFAULT_ROOTS)
    issues = check_structure(skills)
    dup, uniq = check_duplicates(skills)
    issues += dup
    skills = uniq
    issues += check_links(skills)
    issues += check_indexes(skills)
    if a.repo:
        issues += check_repo(a.repo)

    usage = None
    if not a.no_usage:
        dash = a.dsh_home or os.environ.get("DSH_HOME") or ""
        pkg = a.audit_pkg
        if not pkg and dash:
            cand = os.path.join(dash, "profiles", "web", "node_modules",
                                "@zhuobichen", "dsh-capability-audit")
            pkg = cand if os.path.isdir(cand) else ""
        if dash and pkg:
            usage = usage_report(dash, pkg)

    delta = diff_baseline(issues, a.baseline) if a.baseline else None
    print(render(skills, issues, usage, a.repo, delta))

    payload = {
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "skills": [{"dir": s["dir"], "root": s["root"],
                    "name": (s["fm"] or {}).get("name")} for s in skills],
        "issues": [{"level": l, "code": c, "subject": w, "message": m,
                    "key": "%s|%s|%s" % (c, w, m)} for l, c, w, m in issues],
        "usage": usage,
        "delta": delta,
    }
    target = a.json_out or a.save_baseline
    if target:
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    if a.fail_on == "never":
        return 0
    if a.fail_on == "warn":
        return 1 if any(i[0] in ("fail", "warn") for i in issues) else 0
    return 1 if any(i[0] == "fail" for i in issues) else 0


if __name__ == "__main__":
    sys.exit(main())
