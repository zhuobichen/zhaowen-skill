#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-doctor —— 本机 skill 的结构体检 + 使用健康度。

两类检查：
  静态（不依赖 DSH 运行）：
    1. 每个 skill 目录有 SKILL.md，frontmatter 有 name / description
    2. name 与目录名一致、name 符合 ^[a-z0-9][a-z0-9._-]*$、description 长度合适
    3. 跨目录重名、描述高度雷同
    4. SKILL.md 里的相对链接、被点名的 scripts/ 文件是否存在
    5. 两个索引的一致性：~/.claude/skills/INDEX.md、zhaowen-skill 的 skill-catalog.json
  动态（可选，读 DSH 会话日志）：
    6. 装了但从未使用、机会多但触发少、每轮都在付上下文成本却几乎不用

用法：
  python doctor.py                      # 全部检查
  python doctor.py --json out.json      # 附带机器可读结果
  python doctor.py --no-usage           # 跳过使用统计（不扫会话日志，快）
  python doctor.py --roots DIR [DIR…]   # 覆盖扫描根
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
DEFAULT_ROOTS = [
    os.path.join(HOME, ".claude", "skills"),
    os.path.join(HOME, ".agents", "skills"),
]
INDEX_MD = os.path.join(HOME, ".claude", "skills", "INDEX.md")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
SCRIPT_RE = re.compile(r"(?:^|[\s`'\"(])((?:scripts|references|templates|assets)/[A-Za-z0-9._\-/]+)")
FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)


def parse_frontmatter(text):
    m = FM_RE.match(text)
    if not m:
        return {}
    out = {}
    key = None
    buf = []
    for raw in m.group(1).splitlines():
        if not raw.strip():
            continue
        if raw.startswith((" ", "\t")) and key:
            buf.append(raw.strip())
            continue
        mm = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", raw)
        if mm:
            if key and buf:
                out[key] = " ".join(buf)
            key, val = mm.group(1), mm.group(2).strip()
            buf = [val] if val and val not in (">", "|", ">-", "|-") else []
        else:
            if key:
                buf.append(raw.strip())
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
                "fm": parse_frontmatter(text) if text else {},
            })
    return skills


def check_structure(skills):
    issues = []
    for s in skills:
        name = s["fm"].get("name") or ""
        desc = s["fm"].get("description") or ""
        if not s["has_md"]:
            issues.append(("fail", "missing-skill-md", s["dir"], "目录里没有 SKILL.md"))
            continue
        if not s["fm"]:
            issues.append(("fail", "no-frontmatter", s["dir"], "SKILL.md 没有 YAML frontmatter"))
            continue
        if not name:
            issues.append(("fail", "no-name", s["dir"], "frontmatter 缺 name"))
        elif name != s["dir"]:
            issues.append(("warn", "name-mismatch", s["dir"],
                           "name=%r 与目录名不一致（装到技能目录时按目录名识别）" % name))
        if name and not NAME_RE.match(name):
            issues.append(("warn", "name-charset", s["dir"], "name 含大写/非 ASCII：%r" % name))
        if not desc:
            issues.append(("fail", "no-description", s["dir"], "frontmatter 缺 description"))
        else:
            if len(desc) < 40:
                issues.append(("warn", "desc-short", s["dir"],
                               "description 只有 %d 字符，触发词可能不够" % len(desc)))
            if len(desc) > 1200:
                issues.append(("warn", "desc-long", s["dir"],
                               "description 有 %d 字符，每轮上下文成本偏高" % len(desc)))
            if not re.search(r"[\u4e00-\u9fff]", desc):
                issues.append(("warn", "desc-no-chinese", s["dir"],
                               "description 里没有中文——中文提问可能匹配不到（看是否真的只面向英文场景）"))
    return issues


def check_duplicates(skills):
    issues = []
    # 同一个 skill 同时出现在 ~/.claude 与 ~/.agents（常见软链/副本）不算问题
    by_real = {}
    for s in skills:
        try:
            real = os.path.realpath(s["path"])
        except OSError:
            real = s["path"]
        by_real.setdefault(real, []).append(s)
    uniq = []
    for real, group in by_real.items():
        uniq.append(group[0])
        if len(group) > 1:
            roots = sorted({g["root"] for g in group})
            if len(roots) > 1:
                issues.append(("info", "same-skill-two-roots", group[0]["dir"],
                               "同一目录被两个技能根共享（%s），不会重复占用上下文" % ", ".join(roots)))

    seen = {}
    for s in uniq:
        name = (s["fm"].get("name") or s["dir"]).lower()
        seen.setdefault(name, []).append(s["dir"])
    for name, dirs in seen.items():
        if len(dirs) > 1:
            issues.append(("warn", "duplicate-name", name, "同名但内容不同的 skill：%s" % ", ".join(dirs)))
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            a = uniq[i]["fm"].get("description") or ""
            b = uniq[j]["fm"].get("description") or ""
            if len(a) < 60 or len(b) < 60:
                continue
            r = difflib.SequenceMatcher(None, a[:500], b[:500]).ratio()
            if r > 0.85:
                issues.append(("warn", "desc-similar", uniq[i]["dir"],
                               "与 %s 的描述相似度 %.2f，考虑合并或补差异" % (uniq[j]["dir"], r)))
    return issues, uniq


def check_links(skills):
    issues = []
    for s in skills:
        text = s["text"]
        if not text:
            continue
        for target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            rel = target.split("#")[0].strip()
            if not rel:
                continue
            p = os.path.normpath(os.path.join(s["path"], rel))
            if not os.path.exists(p):
                issues.append(("warn", "dead-link", s["dir"], "链接指向不存在的文件：%s" % target))
        for ref in set(SCRIPT_RE.findall(text)):
            p = os.path.normpath(os.path.join(s["path"], ref))
            if not os.path.exists(p):
                issues.append(("warn", "missing-ref", s["dir"], "正文点名但文件不存在：%s" % ref))
    return issues


def check_indexes(skills):
    issues = []
    names = {s["dir"] for s in skills}
    if os.path.isfile(INDEX_MD):
        with open(INDEX_MD, encoding="utf-8", errors="replace") as fh:
            idx = fh.read()
        listed = set(re.findall(r"\[\[([^\]]+)\]\]", idx))
        for n in sorted(names - listed):
            issues.append(("warn", "index-missing", n, "已安装但没登记进 ~/.claude/skills/INDEX.md"))
        for n in sorted(listed - names):
            issues.append(("warn", "index-stale", n, "INDEX.md 里登记了但目录不存在"))
    return issues


def check_repo(repo):
    issues = []
    cat = os.path.join(repo, "skill-catalog.json")
    if not os.path.isfile(cat):
        return issues
    try:
        with open(cat, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:  # noqa: BLE001
        return [("fail", "catalog-unparsable", repo, "skill-catalog.json 解析失败: %s" % e)]
    dirs = {d for d in os.listdir(repo)
            if os.path.isfile(os.path.join(repo, d, "SKILL.md"))}
    entries = {s["name"] for s in data.get("skills", [])}
    index_only = {s["name"] for s in data.get("index_only", [])}
    for n in sorted(dirs - entries - index_only):
        issues.append(("warn", "catalog-missing", n, "仓库里有目录但 catalog 没登记"))
    for n in sorted(entries - dirs):
        issues.append(("warn", "catalog-stale", n, "catalog 登记了但仓库里没有目录"))
    for s in data.get("skills", []):
        p = os.path.join(repo, s.get("path", "").rstrip("/"))
        if s.get("path") and not os.path.isdir(p):
            issues.append(("warn", "catalog-path", s["name"], "path 指向不存在的目录"))
        ui = s.get("ui_metadata")
        if ui and not os.path.isfile(os.path.join(p, ui)):
            issues.append(("warn", "catalog-ui", s["name"], "ui_metadata 指向不存在的文件"))
    return issues


def usage_report(dsh_home, audit_pkg):
    """调用 @zhuobichen/dsh-capability-audit 的 scan/aggregate 拿使用健康度。"""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage_probe.mjs")
    if not os.path.isfile(script) or not os.path.isdir(audit_pkg):
        return None
    try:
        out = subprocess.run(
            ["node", script, dsh_home, audit_pkg],
            capture_output=True, text=True, encoding="utf-8", timeout=300,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        if out.returncode != 0:
            return {"error": (out.stderr or "")[:500]}
        return json.loads(out.stdout)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def render(skills, issues, usage, repo_label):
    by_level = {"fail": [], "warn": [], "info": []}
    for it in issues:
        by_level[it[0]].append(it)
    lines = []
    lines.append("# skill-doctor 体检报告")
    lines.append("")
    lines.append("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("- 扫描：%d 个 skill，来自 %s" % (len(skills), ", ".join(sorted({s["root"] for s in skills}))))
    lines.append("- 结论：**失败 %d / 警告 %d**%s" % (
        len(by_level["fail"]), len(by_level["warn"]),
        "" if repo_label else "（未检查仓库索引）"))
    lines.append("")
    if by_level["fail"]:
        lines.append("## 失败（会直接导致装不上/识别不到）")
        for lvl, code, who, msg in by_level["fail"]:
            lines.append("- `%s` %s：%s" % (who, code, msg))
        lines.append("")
    if by_level["warn"]:
        lines.append("## 警告")
        for lvl, code, who, msg in by_level["warn"]:
            lines.append("- `%s` %s：%s" % (who, code, msg))
        lines.append("")
    if usage and "error" not in usage:
        lines.append("## 使用健康度（来自 DSH 会话日志）")
        skills_tbl = usage.get("skills", [])
        if skills_tbl:
            lines.append("")
            lines.append("| skill | 首次可用 | 机会 | 触发 | 触发率 | 结论 |")
            lines.append("|---|---|---|---|---|---|")
            for s in skills_tbl:
                rate = s.get("triggerRate")
                verdict = "未用过" if not s.get("triggered") else (
                    "漏触发" if rate is not None and rate < 0.3 else "正常")
                lines.append("| %s | %s | %s | %s | %s | %s |" % (
                    s.get("name"), s.get("availableSince") or "-",
                    s.get("opportunities", 0), s.get("triggered", 0),
                    "-" if rate is None else "%.0f%%" % (rate * 100), verdict))
        adv = usage.get("advice", [])
        if adv:
            lines.append("")
            lines.append("### 建议")
            for a in adv[:20]:
                lines.append("- [%s] %s · %s：%s" % (
                    a.get("severity"), a.get("code"), a.get("subject"), a.get("detail")))
    elif usage and "error" in usage:
        lines.append("## 使用健康度")
        lines.append("")
        lines.append("统计失败（不影响上面的结构检查）：%s" % usage["error"])
    if not issues:
        lines.append("没有发现问题。")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="*", default=None)
    ap.add_argument("--repo", default="", help="zhaowen-skill 仓库路径（可选）")
    ap.add_argument("--json", dest="json_out", default="")
    ap.add_argument("--no-usage", action="store_true")
    ap.add_argument("--dsh-home", default=os.environ.get("DSH_HOME", ""))
    ap.add_argument("--audit-pkg", default="")
    a = ap.parse_args()

    roots = a.roots or DEFAULT_ROOTS
    skills = load_skills(roots)
    issues = []
    issues += check_structure(skills)
    dup_issues, uniq = check_duplicates(skills)
    issues += dup_issues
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

    report = render(skills, issues, usage, a.repo)
    print(report)
    if a.json_out:
        payload = {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "skills": [{"dir": s["dir"], "root": s["root"],
                        "name": s["fm"].get("name"),
                        "descriptionLength": len(s["fm"].get("description") or "")} for s in skills],
            "issues": [{"level": l, "code": c, "subject": w, "message": m} for l, c, w, m in issues],
            "usage": usage,
        }
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    return 1 if any(i[0] == "fail" for i in issues) else 0


if __name__ == "__main__":
    sys.exit(main())
