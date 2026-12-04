#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dsh-doctor / checkup.py —— 三源汇总评分器。

把 platform.py、skill-doctor、mcp-doctor 的 JSON 结果映射到统一域，
按 kgraph57/claude-code-doctor 的评分模型（MIT，见仓库 UPSTREAM 说明）出总分：

  burden = 3×high + 1×medium + 0.25×low
  score  = max(5, 100 - 5×burden)
  等级   A 95-100 / B 80-94 / C 55-79 / D 25-54 / E 0-24
  覆盖   有 high → 该域最高 C；有 critical → 该域 E；任一域 E → 总分最高 C
  未扫描的域不给分、不进均值（不给默认 A）

用法：
  python checkup.py --platform p.json --skill s.json --mcp m.json \
      --out report.md --json checkup.json --baseline last-checkup.json
"""
import argparse
import io
import json
import os
import time

DOMAINS = [
    ("安装与版本", "install"), ("宿主进程", "host"), ("配置与密钥", "config"),
    ("插件与组合", "plugins"), ("会话存储", "sessions"), ("定时任务", "schedules"),
    ("Skills", "skills"), ("MCP", "mcp"), ("磁盘卫生", "disk"),
]

SEV_MAP_SKILL = {"fail": "high", "warn": "medium", "info": "low"}


def load(path):
    if not path or not os.path.isfile(path):
        return None
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)


def norm_platform(data):
    out = []
    for x in (data or {}).get("findings", []):
        out.append({
            "domain": x.get("domain", "会话存储"),
            "title": x.get("title", ""),
            "severity": x.get("severity", "low"),
            "effort": x.get("effort", "low"),
            "detail": x.get("detail", ""),
            "recommendation": x.get("recommendation", ""),
            "critical": bool(x.get("critical")),
        })
    return out


def norm_skill(data):
    """skill-doctor JSON → findings（结构问题进 Skills 域，使用建议附注）。"""
    out = []
    if not data:
        return out
    for i in data.get("issues", []):
        out.append({
            "domain": "Skills",
            "title": "%s · %s" % (i.get("subject"), i.get("code")),
            "severity": SEV_MAP_SKILL.get(i.get("level"), "low"),
            "effort": "low",
            "detail": i.get("message", ""),
            "recommendation": "",
            "critical": False,
        })
    usage = data.get("usage") or {}
    installed = {s.get("name"): s.get("installed", True) for s in (usage.get("skills") or [])}
    rate_based = {}   # subject -> finding（同一触发率只计一次）
    for a in (usage.get("advice") or []):
        code = str(a.get("code", ""))
        if not code.startswith("skill-"):
            continue
        if a.get("severity") != "high":
            continue  # 只把 high 建议升格为 finding，其余留在明细表
        subject = a.get("subject")
        if installed.get(subject) is False:
            continue  # 已卸载/已归档的 skill，历史建议不再算数
        ev = a.get("evidence") or {}
        # 装不满 30 天的 skill，「从未使用」必然成立，不构成结论
        if code == "skill-never-used" and (ev.get("availableForDays") or 0) < 30:
            continue
        item = {
            "domain": "Skills",
            "title": "%s · %s" % (subject, code),
            "severity": "medium",
            "effort": "low",
            "detail": json.dumps(ev, ensure_ascii=False)[:200],
            "recommendation": a.get("detail", ""),
            "critical": False,
        }
        if code in ("skill-trigger-mismatch", "skill-costly-idle"):
            # 两者同源于一个触发率，分开算等于重复扣分：合并成一条，处方拼起来
            prev = rate_based.get(subject)
            if prev:
                prev["title"] = "%s · 触发率低" % subject
                prev["recommendation"] = "%s；另：%s" % (prev["recommendation"], a.get("detail", ""))
                continue
            rate_based[subject] = item
        out.append(item)
    return out


def norm_mcp(data):
    out = []
    if not data:
        return out
    for name, items in (data.get("checks") or {}).items():
        for i in items:
            out.append({
                "domain": "MCP",
                "title": "%s · %s" % (name, i.get("code")),
                "severity": "high" if i.get("level") == "fail" else
                            ("medium" if i.get("level") == "warn" else "low"),
                "effort": "low",
                "detail": i.get("message", ""),
                "recommendation": "",
                "critical": False,
            })
    for name, p in (data.get("probes") or {}).items():
        if not p.get("ok"):
            out.append({
                "domain": "MCP",
                "title": "%s · 探活失败" % name,
                "severity": "high", "effort": "medium",
                "detail": "%s: %s" % (p.get("code"), p.get("error", "")),
                "recommendation": "先手工起一次看 stderr，再决定修或禁用",
                "critical": False,
            })
    return out


def score_domain(items):
    burden = sum({"high": 3, "medium": 1, "low": 0.25}.get(x["severity"], 0.25)
                 for x in items)
    score = max(5, int(round(100 - 5 * burden)))
    grade = ("A" if score >= 95 else "B" if score >= 80 else
             "C" if score >= 55 else "D" if score >= 25 else "E")
    if any(x.get("critical") for x in items):
        grade = "E"
    elif grade in ("A", "B") and any(x["severity"] == "high" for x in items):
        grade = "C"
    return score, grade


def build(platform, skill, mcp, baseline):
    findings = norm_platform(platform) + norm_skill(skill) + norm_mcp(mcp)
    scanned = set(x["domain"] for x in findings)
    # 有数据源就算扫过（即使 0 findings）
    if platform:
        scanned |= {"安装与版本", "宿主进程", "配置与密钥", "会话存储", "定时任务", "磁盘卫生"}
    if skill:
        scanned.add("Skills")
    if mcp:
        scanned.add("MCP")

    systems = []
    for name, short in DOMAINS:
        if name not in scanned:
            systems.append({"domain": name, "short": short, "grade": None,
                            "score": None, "findings": []})
            continue
        items = [x for x in findings if x["domain"] == name]
        s, g = score_domain(items)
        systems.append({"domain": name, "short": short, "grade": g, "score": s,
                        "findings": items})

    measured = [x for x in systems if x["score"] is not None]
    overall_score = int(round(sum(x["score"] for x in measured) / len(measured))) if measured else None
    overall_grade = None
    if overall_score is not None:
        overall_grade = ("A" if overall_score >= 95 else "B" if overall_score >= 80 else
                         "C" if overall_score >= 55 else "D" if overall_score >= 25 else "E")
        if any(x["grade"] == "E" for x in measured) and overall_grade in ("A", "B"):
            overall_grade = "C"
    red_flags = [x["title"] for x in findings if x.get("critical")]

    delta = None
    if baseline:
        old = {s["domain"]: s for s in baseline.get("systems", [])}
        delta = {"score": (overall_score - baseline["overall_score"])
                 if (overall_score is not None and baseline.get("overall_score") is not None)
                 else None,
                 "grades": {s["domain"]: (old.get(s["domain"], {}).get("grade"), s["grade"])
                            for s in measured if old.get(s["domain"], {}).get("grade") != s["grade"]},
                 "at": baseline.get("generatedAt")}
    return {"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "scoringModel": "kgraph57-claude-code-doctor@v0.13-adapted",
            "overall_score": overall_score, "overall_grade": overall_grade,
            "red_flags": red_flags, "systems": systems, "delta": delta}


def render_md(ck, notes):
    L = ["# DSH 能力体检 · 综合评分", ""]
    L.append("- 时间：%s" % ck["generatedAt"].replace("T", " "))
    L.append("- 评分模型：%s（burden=3H+1M+0.25L，high 封顶 C，critical 强制 E）"
             % ck["scoringModel"])
    if notes:
        for k, v in notes.items():
            L.append("- %s：%s" % (k, v))
    L.append("")
    L.append("## 总评：**%s**（%s/100）" % (ck["overall_grade"] or "-", ck["overall_score"]))
    if ck.get("delta"):
        d = ck["delta"]
        if d.get("score") is not None:
            L.append("- 与上次（%s）相比：**%+d 分**" % (d["at"], d["score"]))
        if d.get("grades"):
            L.append("- 等级变化：%s" % "，".join(
                "%s %s→%s" % (k, a or "-", b or "-") for k, (a, b) in d["grades"].items()))
    L.append("")
    if ck["red_flags"]:
        L.append("## 🚩 RED FLAGS（一票否决项）")
        for r in ck["red_flags"]:
            L.append("- %s" % r)
        L.append("")
    L.append("## 分域评分")
    L.append("")
    L.append("| 域 | 等级 | 得分 | high | med | low |")
    L.append("|---|---|---|---|---|---|")
    for s in ck["systems"]:
        if s["score"] is None:
            L.append("| %s | 未测 | - | - | - | - |" % s["domain"])
            continue
        f = s["findings"]
        L.append("| %s | **%s** | %d | %d | %d | %d |" % (
            s["domain"], s["grade"], s["score"],
            sum(1 for x in f if x["severity"] == "high"),
            sum(1 for x in f if x["severity"] == "medium"),
            sum(1 for x in f if x["severity"] == "low")))
    L.append("")
    for s in ck["systems"]:
        highs = [x for x in s["findings"] if x["severity"] == "high" or x.get("critical")]
        if not highs:
            continue
        L.append("## %s —— 需要处理的" % s["domain"])
        for x in highs:
            L.append("- **%s**%s" % (x["title"], " 🚩" if x.get("critical") else ""))
            if x.get("detail"):
                L.append("  - 证据：%s" % str(x["detail"])[:200])
            if x.get("recommendation"):
                L.append("  - 处方：%s" % x["recommendation"])
        L.append("")
    meds = [x for s in ck["systems"] for x in s["findings"]
            if x["severity"] == "medium" and not x.get("critical")]
    if meds:
        L.append("## 本周内处理（medium，共 %d 条）" % len(meds))
        for x in meds[:25]:
            L.append("- [%s] %s%s" % (x["domain"], x["title"],
                                      " → " + x["recommendation"] if x.get("recommendation") else ""))
        L.append("")
    lows = sum(1 for s in ck["systems"] for x in s["findings"] if x["severity"] == "low")
    L.append("## 其余 %d 条 low 级明细见 JSON。" % lows)
    L.append("")
    L.append("> 使用类 finding 来自全部历史会话的统计：今天改了 description 或刚归档的 skill，"
             "要等新会话跑过才会反映到触发率上，别把历史结论当成现状。")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="")
    ap.add_argument("--skill", default="")
    ap.add_argument("--mcp", default="")
    ap.add_argument("--baseline", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--json", dest="json_out", default="")
    a = ap.parse_args()

    platform, skill, mcp = load(a.platform), load(a.skill), load(a.mcp)
    if not any((platform, skill, mcp)):
        raise SystemExit("至少给一个输入 JSON（--platform/--skill/--mcp）")
    baseline = load(a.baseline)
    ck = build(platform, skill, mcp, baseline)
    notes = (platform or {}).get("notes") or {}
    md = render_md(ck, notes)
    print(md)
    if a.out:
        io.open(a.out, "w", encoding="utf-8", newline="\n").write(md)
    if a.json_out:
        with io.open(a.json_out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(ck, fh, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    main()
