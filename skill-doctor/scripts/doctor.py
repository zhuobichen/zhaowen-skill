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
import hashlib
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
    "catalog-index-only-local": "fail",
    "catalog-duplicate": "fail",
    "catalog-material-path": "warn",
    "material-has-skill-md": "warn",
    "name-mismatch": "warn",
    "name-charset": "info",
    "name-too-long": "warn",
    "desc-short": "warn",
    "desc-long": "warn",
    "desc-no-trigger": "warn",
    "desc-no-chinese": "info",
    "duplicate-name": "warn",
    "duplicate-identical": "info",
    "desc-similar": "warn",
    "missing-ref": "warn",
    "index-missing": "warn",
    "index-stale": "warn",
    "catalog-missing": "warn",
    "catalog-stale": "warn",
    "catalog-path": "warn",
    "catalog-ui": "warn",
    "same-skill-two-roots": "info",
    # 逻辑矛盾
    "exclusion-cycle": "warn",
    "exclusion-conflict": "warn",
    "exclusion-dangling": "info",
    "ref-unknown": "info",
    "fact-conflict": "warn",
    "flag-conflict": "warn",
    "self-contradiction": "warn",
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


def _material_names(root):
    """catalog 的 materials[] 里登记的资料目录：没有 SKILL.md 是它们的正常状态。

    materials 表达「这个目录是说明与笔记，不是 skill」——典型是
    `context-engineering/`（只有 README 与笔记）。扫描器按目录遍历时，不能把
    它们算成「丢了 SKILL.md 的技能」。清单可能在技能根本身（仓库被直接当根用），
    也可能在它的上一级（仓库根放清单、技能都放在子目录里），两处都看。
    """
    cands = [os.path.join(root, "skill-catalog.json"),
             os.path.join(os.path.dirname(os.path.normpath(root)), "skill-catalog.json")]
    for cat in cands:
        if not os.path.isfile(cat):
            continue
        try:
            with open(cat, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001
            continue
        rows = data.get("materials") if isinstance(data, dict) else None
        if isinstance(rows, list):
            return {r["name"] for r in rows
                    if isinstance(r, dict) and isinstance(r.get("name"), str) and r["name"].strip()}
        return set()   # 找到了清单就按它算，不要再往上找别人的清单
    return set()


def load_skills(roots):
    skills = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        materials = _material_names(root)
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
                "material": entry in materials,
            })
    return skills


def issue(code, who, msg):
    return (SEVERITY.get(code, "warn"), code, who, msg)


def check_structure(skills):
    out = []
    for s in skills:
        fm = s["fm"]
        if not s["has_md"]:
            if s.get("material"):
                continue  # 资料目录（materials[]）没有 SKILL.md 是正常的，不是缺失技能
            out.append(issue("missing-skill-md", s["dir"], "目录里没有 SKILL.md"))
            continue
        if s.get("material"):
            out.append(issue("material-has-skill-md", s["dir"],
                             "catalog 的 materials[] 登记为资料，但目录里有 SKILL.md：二者取一"))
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
        seen.setdefault(key, []).append(s)
    for name, group in seen.items():
        if len(group) < 2:
            continue
        hashes = {}
        for s in group:
            h = hashlib.sha256((s["text"] or "").encode("utf-8")).hexdigest()[:12]
            hashes.setdefault(h, []).append(s["dir"])
        if len(hashes) == 1:          # 内容完全一致：只是装了两份，不算漂移
            out.append(issue("duplicate-identical", name,
                             "同一 skill 装了两份且内容一致（%s），不占额外上下文，可择机删一份"
                             % ", ".join(group[0:0] + [g["dir"] for g in group])))
        else:
            out.append(issue("duplicate-name", name,
                             "同名但内容不同（可能是版本漂移）：%s"
                             % "；".join("%s ← %s" % (h, ", ".join(ds)) for h, ds in hashes.items())))
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            a = str((uniq[i]["fm"] or {}).get("description") or "")
            b = str((uniq[j]["fm"] or {}).get("description") or "")
            if len(a) < 40 or len(b) < 40:
                continue
            # 同一 skill 的两份相同副本：自己跟自己比没有意义
            if uniq[i]["dir"] == uniq[j]["dir"] or (uniq[i]["text"] == uniq[j]["text"]
                                                     and (uniq[i]["fm"] or {}).get("name")
                                                     == (uniq[j]["fm"] or {}).get("name")):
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
    # materials[] 里的资料目录不是技能，不该要求它出现在技能索引里
    names = {s["dir"] for s in skills if not s.get("material")}
    if os.path.isfile(index_md):
        with open(index_md, encoding="utf-8", errors="replace") as fh:
            idx = fh.read()
        listed = {m.strip() for m in re.findall(r"\[\[([^\]]+)\]\]", idx)}
        # 说明文字里的 `[[...]]` 是示例，不是条目
        listed = {n for n in listed if n and "..." not in n and re.match(r"^[A-Za-z0-9._-]+$", n)}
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
    if not isinstance(data, dict) or not isinstance(data.get("skills"), list):
        return [issue("catalog-unparsable", repo, "缺少 skills 数组")]
    groups = []
    seen = set()
    for key in ("skills", "index_only", "materials"):
        rows = data.get(key, [])
        if not isinstance(rows, list):
            return [issue("catalog-unparsable", repo, key + " 必须是数组")]
        names = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
                return [issue("catalog-unparsable", repo, key + " 包含无效条目")]
            name = row["name"]
            if name in seen:
                out.append(issue("catalog-duplicate", name, "清单中重复登记"))
            seen.add(name)
            names.add(name)
        groups.append(names)
    entries, index_only, materials = groups
    for n in sorted(index_only & dirs):
        out.append(issue("catalog-index-only-local", n, "只索引的项目仍有本地副本，请核对来源和授权"))
    # 登记为资料却又有 SKILL.md：不是「漏登记」，而是登记过时，给专门的提示
    for n in sorted(materials & dirs):
        out.append(issue("material-has-skill-md", n,
                         "catalog 的 materials[] 登记为资料，但目录里有 SKILL.md：二者取一"))
    for n in sorted(dirs - entries - index_only - materials):
        out.append(issue("catalog-missing", n, "仓库里有目录但 catalog 没登记"))
    for n in sorted(entries - dirs):
        out.append(issue("catalog-stale", n, "catalog 登记了但仓库里没有目录"))
    for m in data.get("materials", []):
        p = os.path.join(repo, str(m.get("path") or "").rstrip("/"))
        if not os.path.isdir(p):
            out.append(issue("catalog-material-path", m["name"], "materials 登记的资料目录不存在或 path 不对"))
    for s in data.get("skills", []):
        p = os.path.join(repo, str(s.get("path") or "").rstrip("/"))
        if not os.path.isdir(p) or os.path.normpath(p) != os.path.normpath(os.path.join(repo, s["name"])):
            out.append(issue("catalog-path", s["name"], "path 与技能目录不一致或目录不存在"))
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


# ------------------------------------------------------------- 逻辑矛盾检查
# 「不要用于 T（用 B）」→ 把 T 指派给 B
EXCLUDE_RE = re.compile(
    r"(?:不要用于|不用于|别拿它|不要拿它|不负责)[：:，,\s]*([^（(。；;、，,\n]{2,30})"
    r"(?:[（(]\s*(?:(?:用|见|改|改用|那个用)\s*)?`?([A-Za-z][A-Za-z0-9_.-]{2,40})`?"
    r"(?:\s*skill)?\s*[）)])?"
)
# 事实型键：同一个键在不同 skill 里写了不同值 → 漂移
FACT_KEYS = ("DSH_HOME", "DSH_WEB_URL", "PORT", "CLI", "PYTHON", "NODE", "NODE_PATH")
FACT_RE = re.compile(
    r"\b(" + "|".join(FACT_KEYS) + r")\b\s*(?:=|:|＝)\s*[`\"']?([^\s`\"'，,。；;|)）]{3,120})"
)
# 「必须/禁止 + 开关」
FLAG_RE = re.compile(r"`(--?[A-Za-z][A-Za-z0-9_-]{1,30})`")
MUST_RE = re.compile(r"(必须|务必|一定|只能|总是|always|must)[^\n]{0,40}")
BAN_RE = re.compile(r"(禁止|不要|绝不|不能|不允许|never|must not)[^\n]{0,40}")


def _norm_topic(t):
    t = re.sub(r"[\s`\"'（）()。，,；;：:、]+", "", str(t))
    return t[:20]


def _plain(s, limit=800):
    """去标点空白但不截到 20 字——判断"描述里有没有这个词"必须看全文。"""
    return re.sub(r"[\s`\"'（）()。，,；;：:、]+", "", str(s))[:limit]


def check_contradictions(skills):
    """跨 skill / 单 skill 内的逻辑矛盾。纯文本模式，不做语义推断。"""
    out = []
    names = {s["dir"] for s in skills}
    desc_of = {s["dir"]: str((s["fm"] or {}).get("description") or "") for s in skills}
    body_of = {s["dir"]: re.sub(r"^---.*?---", "", s["text"] or "", count=1, flags=re.S) for s in skills}

    # 1) 归属：A 把 T 指给 B，B 又把 T 推回 A（或推给 C 再回 A）
    edges = {}   # (topic, from_skill) -> target
    for s in skills:
        text = s["text"]
        if not text:
            continue
        for m in EXCLUDE_RE.finditer(text):
            topic, target = _norm_topic(m.group(1)), (m.group(2) or "").strip()
            if topic and target:
                edges[(topic, s["dir"])] = target

    for (topic, a), b in sorted(edges.items()):
        if b not in names:
            out.append(issue("ref-unknown", a,
                             "把「%s」指给了 `%s` —— 它不是已安装的 skill（也可能是工具名，确认一下）"
                             % (topic, b)))
            continue
        back = edges.get((topic, b))
        if back == a:
            out.append(issue("exclusion-cycle", a,
                             "「%s」归属成环：%s 说用 %s，%s 又说用 %s" % (topic, a, b, b, a)))
        elif back and back != b:
            out.append(issue("exclusion-conflict", a,
                             "「%s」归属冲突：%s→%s，但 %s→%s" % (topic, a, b, b, back)))
        elif back is None and topic not in _plain(desc_of.get(b, "") + body_of.get(b, "")[:4000]):
            out.append(issue("exclusion-dangling", a,
                             "把「%s」指给 %s，但 %s 的描述里没有这个主题" % (topic, b, b)))

    # 2) 事实冲突：同一个键写了不同值
    facts = {}
    for s in skills:
        for m in FACT_RE.finditer(s["text"]):
            key, val = m.group(1), m.group(2).strip().strip("`\"'")
            val = val.rstrip(".,;")
            if not val or val.startswith(("$", "%", "<", "{")):
                continue
            facts.setdefault(key, {}).setdefault(val, set()).add(s["dir"])
    for key, vals in sorted(facts.items()):
        if len(vals) < 2:
            continue
        who = "；".join("%s ← %s" % (v, ", ".join(sorted(ss)))
                       for v, ss in sorted(vals.items()))
        involved = sorted({d for ss in vals.values() for d in ss})
        out.append(issue("fact-conflict", involved[0],
                         "%s 在不同 skill 里取值不同，至少一处已过期：%s" % (key, who)))

    # 3) 指令冲突：同一开关，一处必须、一处禁止
    stance = {}
    for s in skills:
        for line in s["text"].splitlines():
            flags = FLAG_RE.findall(line)
            if not flags:
                continue
            must = bool(MUST_RE.search(line))
            ban = bool(BAN_RE.search(line))
            # 文档里在「描述这条规则」时会同时出现两个词（如 | 必须 | 禁止 |），不当成矛盾
            quoted = bool(re.search(r"[「\"“]必须[」\"”]", line)) and bool(
                re.search(r"[「\"“]禁止[」\"”]", line))
            if must == ban:
                if must and ban and not quoted:
                    out.append(issue("self-contradiction", s["dir"],
                                     "同一行同时说必须和禁止：%s" % line.strip()[:80]))
                continue
            for f in flags:
                stance.setdefault(f, {}).setdefault("必须" if must else "禁止", set()).add(s["dir"])
    for flag, groups in sorted(stance.items()):
        if "必须" in groups and "禁止" in groups:
            a = sorted(groups["必须"])
            b = sorted(groups["禁止"])
            out.append(issue("flag-conflict", a[0],
                             "`%s` 一处要求必须用（%s），另一处禁止用（%s）"
                             % (flag, ", ".join(a), ", ".join(b))))

    # 4) 自身矛盾：自称默认 dry-run，却给了 --apply 的例子且没说"显式开启"
    for s in skills:
        text = s["text"]
        if not text:
            continue
        if not re.search(r"默认[^\n]{0,12}(dry-?run|不写入|只读|不发送)", text, re.I):
            continue
        if "--apply" not in text:
            continue
        if re.search(r"(显式|明确|手动|需要|确认)[^\n]{0,24}--apply"
                     r"|--apply[^\n]{0,24}(才|确认|显式|手动)", text, re.I):
            continue
        out.append(issue("self-contradiction", s["dir"],
                         "自称默认 dry-run，但正文用 --apply 却没强调「显式开启」"))
    return out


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

    samples = []

    def mk(name, body, files=()):
        samples.append(name)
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
    mk("same-a", "---\nname: same-skill\ndescription: 当用户要验证两份相同副本时使用，这两个目录内容一模一样，应该判为 duplicate-identical 而不是漂移。\n---\n")
    mk("same-b", "---\nname: same-skill\ndescription: 当用户要验证两份相同副本时使用，这两个目录内容一模一样，应该判为 duplicate-identical 而不是漂移。\n---\n")
    mk("dup-a", "---\nname: dup-a\ndescription: 当用户要验证同名漂移时使用，这一份讲的是浮点数误差与重算策略，描述与另一份完全不同。\n---\n")
    mk("dup-c", "---\nname: dup-a\ndescription: 当用户要验证同名漂移时使用，这一份讲的是字符串编码与截断策略，和 dup-a 的另一份内容不一样。\n---\n")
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

    # —— 逻辑矛盾样本 ——
    mk("cyc-a", "---\nname: cyc-a\ndescription: 当用户要验证归属循环时使用，这个样本把「翻译」推给 cyc-b，而 cyc-b 又推回来。\n---\n\n不要用于翻译（用 cyc-b）。\n")
    mk("cyc-b", "---\nname: cyc-b\ndescription: 当用户要验证归属循环时使用，它把「翻译」推回 cyc-a，形成闭环。\n---\n\n不要用于翻译（用 cyc-a）。\n")
    mk("fact-a", "---\nname: fact-a\ndescription: 当用户要验证事实冲突时使用，这里写的 DSH_HOME 与 fact-b 里的不一致。\n---\n\nDSH_HOME = D:\\\\dsh-a\\\\home\n")
    mk("fact-b", "---\nname: fact-b\ndescription: 当用户要验证事实冲突时使用，这里写的 DSH_HOME 与 fact-a 里的不一致。\n---\n\nDSH_HOME = D:\\\\dsh-b\\\\home\n")
    mk("flag-a", "---\nname: flag-a\ndescription: 当用户要验证开关冲突时使用，这里要求必须加 --apply 才算执行。\n---\n\n必须加 `--apply`。\n")
    mk("flag-b", "---\nname: flag-b\ndescription: 当用户要验证开关冲突时使用，这里禁止使用 --apply，与 flag-a 相反。\n---\n\n禁止 `--apply`。\n")
    mk("dangling", "---\nname: dangling\ndescription: 当用户要验证归属落空时使用，它把「排版」指给一个根本不存在的 skill。\n---\n\n不要用于排版（用 ghost-skill）。\n")

    with open(idx, "w", encoding="utf-8") as fh:
        fh.write("- [[good-skill]]\n- [[no-false-link]]\n- [[gone-skill]]\n")

    skills = load_skills([root])
    issues = check_structure(skills)
    dup, uniq = check_duplicates(skills)
    issues += dup
    issues += check_links(uniq)
    issues += check_indexes(uniq, idx)
    issues += check_contradictions(uniq)

    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    for d in ("good-skill", "orphan-skill"):
        os.makedirs(os.path.join(repo, d), exist_ok=True)
        with open(os.path.join(repo, d, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(GOOD if d == "good-skill" else GOOD.replace("good-skill", "orphan-skill"))
    # 资料目录样本：notes 登记为 materials[] 且没有 SKILL.md（不该报错）；
    # stale-notes 登记为资料却又写了 SKILL.md（登记过时）；gone-notes 的 path 不存在
    os.makedirs(os.path.join(repo, "notes"), exist_ok=True)
    os.makedirs(os.path.join(repo, "stale-notes"), exist_ok=True)
    with open(os.path.join(repo, "stale-notes", "SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write(GOOD.replace("good-skill", "stale-notes"))
    with open(os.path.join(repo, "skill-catalog.json"), "w", encoding="utf-8") as fh:
        json.dump({"skills": [{"name": "good-skill", "path": "good-skill/"},
                              {"name": "ghost", "path": "ghost/"}],
                   "materials": [{"name": "notes", "path": "notes/"},
                                 {"name": "stale-notes", "path": "stale-notes/"},
                                 {"name": "gone-notes", "path": "gone-notes/"}]}, fh)
    issues += check_repo(repo)

    expected = {
        "missing-skill-md", "no-frontmatter", "name-mismatch", "no-description",
        "desc-short", "duplicate-name", "duplicate-identical", "desc-similar", "missing-ref",
        "desc-no-trigger", "index-stale", "catalog-missing", "catalog-stale", "catalog-path",
        "catalog-material-path", "material-has-skill-md",
        "exclusion-cycle", "fact-conflict", "flag-conflict", "ref-unknown",
    }
    got = {c for _l, c, _w, _m in issues}
    missed = sorted(expected - got)
    false_pos = [i for i in issues if i[2] in ("good-skill", "no-false-link")]

    print("自检：%d 个假样本，检出 %d 条问题" % (len(samples), len(issues)))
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
    issues += check_contradictions(skills)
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
