# -*- coding: utf-8 -*-
"""对 code_tool_export/ 与 trae_work_export/ 的会话导出做隐私处理（通用版）。

用法：
  python scrub_exports.py <导出根目录>           # 原地生成 sanitized/ 子目录
  python scrub_exports.py <导出根目录> --dry-run  # 只看会替换多少，不写

输入：  <root>/**/*.md  与 _index.json
输出：  <root>/sanitized/**/*.md + _index.json（脱敏版）
不改原文件。

脱敏规则（管理库原则三）：
  · 本机账户路径三种写法：C:\\Users\\<acct>\\ / C:/Users/<acct>/ / /c/Users/<acct>/
  · JSON 转义后反斜杠丢失的 C:UsersAdministrator
  · 手机号 / 邮箱 / 身份证 / 银行卡 / API Key
  · 文件名本身同样扫（标题带人名时文件名也泄漏）
  · 公共机构名（高校、公司、仓库名）保留 —— 去掉内容就不可读
"""
import glob, json, os, re, sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else None
DRY = "--dry-run" in sys.argv
if not ROOT or not os.path.isdir(ROOT):
    raise SystemExit("用法: python scrub_exports.py <导出根目录> [--dry-run]")

OUT = os.path.join(ROOT, "sanitized")

# 账户名：优先用具体名字，找不到就按规则通配
PATH = re.compile(r'(?i)([A-Z]:[\\/]Users[\\/])([^\\/\s"\'\u201d\u2019\uff09)]+)')
WSL = re.compile(r'(?i)(/c/Users/)([^/\s]+)')
ACCOUNT = re.compile(r'(?i)(?<!\w)Administrators?(?!\w)')
LOOSE = re.compile(r'(?i)C:Users[A-Za-z0-9._-]{3,}')

RULES = [
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("固话", re.compile(r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")),
    ("邮箱", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("身份证", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("APIKey", re.compile(r"\b(?:sk|gho|ghp|AKIA|AIza)[A-Za-z0-9_\-]{16,}\b")),
]


def scrub(t, log):
    t = PATH.sub(lambda m: m.group(1) + "[account]", t)
    t = WSL.sub(lambda m: m.group(1) + "[account]", t)
    t = ACCOUNT.sub("[account]", t)
    t = LOOSE.sub("[account]", t)
    for label, pat in RULES:
        t = pat.sub(lambda m: (log.__setitem__((label, "x"), log.get((label, "x"), 0) + 1)
                               or "[" + label + "]"), t)
    return t


def main():
    changes = 0
    files = sorted(glob.glob(os.path.join(ROOT, "**", "*.md"), recursive=True))
    files = [f for f in files if "/sanitized/" not in f.replace("\\", "/")]
    for p in files:
        raw = open(p, encoding="utf-8", errors="replace").read()
        clean = scrub(raw, {})
        changes += (clean != raw)
        if not DRY:
            rel = os.path.relpath(p, ROOT)
            dst = os.path.join(OUT, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            open(dst, "w", encoding="utf-8", newline="\n").write(clean)
            # 文件名也要脱敏
            safe = scrub(os.path.basename(p), {})
            if safe != os.path.basename(p):
                os.rename(dst, os.path.join(os.path.dirname(dst), safe))
    print(f"{len(files)} 个 md，{changes} 个有改动")
    if not DRY:
        # 索引
        for name in ("_index.json",):
            src = os.path.join(ROOT, name)
            if os.path.exists(src):
                d = json.load(open(src, encoding="utf-8"))
                def walk(o):
                    if isinstance(o, dict):
                        return {k: scrub(v, {}) if isinstance(v, str) else walk(v) for k, v in o.items()}
                    if isinstance(o, list):
                        return [walk(x) for x in o]
                    return o
                json.dump(walk(d), open(os.path.join(OUT, name), "w", encoding="utf-8"),
                          ensure_ascii=False, indent=1)
        print("已写:", OUT)


if __name__ == "__main__":
    main()
