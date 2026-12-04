# -*- coding: utf-8 -*-
"""迁移 ZCode / Kimi Code 的会话到 markdown（只读）。

ZCode: 从 db.sqlite 的副本读 session/message/part。
Kimi:  从 ~/.kimi-code/sessions/**/wire.jsonl 读。

输出：code_tool_export/zcode/*.md、code_tool_export/kimi/*.md、_index.json
"""
import glob, json, os, re, shutil, sqlite3, sys
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "code_tool_export")
HOME = os.path.expanduser("~")


def safe(s, n=70):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (s or "").strip()).strip("_ .")
    return (s[:n] or "untitled")


def ms(ts):
    try:
        f = float(ts)
        return datetime.fromtimestamp(f / (1000 if f > 1e11 else 1)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def zcode_export():
    src = os.path.join(HOME, ".zcode", "cli", "db", "db.sqlite")
    cp = os.path.join(BASE, "_zcode_copy.sqlite")
    if not os.path.exists(cp):
        shutil.copy2(src, cp)
    con = sqlite3.connect(cp)
    c_sess, c_msg, c_part = con.cursor(), con.cursor(), con.cursor()

    def cols(cur, table):
        return [r[1] for r in cur.execute('pragma table_info("%s")' % table)]

    sc = cols(c_sess, "session")
    mc = cols(c_msg, "message")
    pc = cols(c_part, "part")
    sessions = [dict(zip(sc, r)) for r in c_sess.execute("select * from session").fetchall()]

    os.makedirs(os.path.join(OUT, "zcode"), exist_ok=True)
    idx = []
    for s in sessions:
        sid = s.get("id")
        title = s.get("title") or ""
        if not title:
            r = c_msg.execute(
                "select data from message where session_id=? and data like '%\"role\":\"user\"%' limit 1",
                (sid,)).fetchone()
            if r:
                try:
                    d = json.loads(r[0])
                    title = "".join(p.get("text", "") for p in (d.get("parts") or [])
                                    if isinstance(p, dict))[:40]
                except Exception:
                    pass
        title = title or "(无标题)"

        msgs = []
        for mr in c_msg.execute("select * from message where session_id=? order by sequence", (sid,)).fetchall():
            m = dict(zip(mc, mr))
            # role 在 data JSON 里，不在列里
            try:
                md = json.loads(m.get("data") or "{}")
            except Exception:
                md = {}
            role = md.get("role")
            if role not in ("user", "assistant"):
                continue
            parts = []
            for pr in c_part.execute("select * from part where message_id=? order by sequence",
                                     (m.get("id"),)).fetchall():
                p = dict(zip(pc, pr))
                try:
                    d = json.loads(p.get("data") or "{}")
                except Exception:
                    continue
                t = d.get("type")
                if t == "text":
                    parts.append(("text", d.get("text") or ""))
                elif t == "reasoning":
                    parts.append(("reasoning", d.get("text") or ""))
                elif t == "tool":
                    st = d.get("state") or {}
                    inp = st.get("input") or {}
                    out = str(st.get("output") or "")[:300]
                    parts.append(("tool", f"`{d.get('tool')}` 输入 `{str(inp)[:160]}`\n```\n{out}\n```"))
                elif t == "step-finish":
                    tok = (d.get("tokens") or {}).get("total")
                    if tok:
                        parts.append(("meta", f"[步结束 · {tok} tokens]"))
            if parts:
                msgs.append((role, parts, m))
        if not msgs:
            continue

        path = os.path.join(OUT, "zcode", safe(title) + "-" + str(sid)[-8:] + ".md")
        L = [f"# {title}", "", f"> ZCode 会话 {sid}｜{ms(s.get('time_created'))}｜{len(msgs)} 条消息", ""]
        for role, parts, m in msgs:
            L += ["## 🧑 我" if role == "user" else "## 🤖 ZCode", ""]
            for t, v in parts:
                if t == "reasoning":
                    L += ["<details><summary>思考过程</summary>\n", v, "\n</details>\n"]
                elif t == "meta":
                    L += [v, ""]
                else:
                    L += [v, ""]
        open(path, "w", encoding="utf-8", newline="\n").write("\n".join(L))
        idx.append({"tool": "zcode", "title": title, "id": sid, "messages": len(msgs),
                    "file": os.path.basename(path)})
        print(f"  ZCode [{len(idx):>2}] {title[:34]:<36} {len(msgs):>4} 条")
    con.close()
    return idx


def kimi_export():
    root = os.path.join(HOME, ".kimi-code", "sessions")
    files = glob.glob(os.path.join(root, "**", "wire.jsonl"), recursive=True)
    os.makedirs(os.path.join(OUT, "kimi"), exist_ok=True)
    idx = []
    for f in files:
        turns, title = [], ""
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                t = d.get("type")
                if t == "context.append_message":
                    msg = d.get("message") or {}
                    role = msg.get("role")
                    txt = msg.get("content")
                    if isinstance(txt, list):
                        txt = "".join(x.get("text", "") for x in txt if isinstance(x, dict))
                    txt = str(txt or "")
                    if role == "user" and not title:
                        title = txt[:40]
                    if role in ("user", "assistant") and txt.strip():
                        turns.append((role, txt.strip(), "text"))
                elif t == "context.append_loop_event":
                    ev = d.get("event") or {}
                    et = ev.get("type")
                    if et == "content.part":
                        p = ev.get("part") or {}
                        tx = p.get("text")
                        if p.get("type") in ("think", "text") and tx and str(tx).strip():
                            turns.append(("assistant", str(tx).strip(), p.get("type")))
                    elif et == "tool.call":
                        turns.append(("tool", f"`{ev.get('name')}` {str(ev.get('args'))[:160]}", "tool"))
                    elif et == "tool.result":
                        r = ev.get("result") or {}
                        turns.append(("tool", "```\n" + str(r.get("output") or "")[:300] + "\n```", "tool"))
        if not turns:
            continue
        sid = os.path.basename(os.path.dirname(os.path.dirname(f)))
        # 同一 sid 可能有多份（备份/多 agent），用相对路径做唯一后缀，避免覆盖
        rel = os.path.relpath(f, root).replace(os.sep, "/")
        uniq = re.sub(r"[^A-Za-z0-9]+", "-", rel)[-24:]
        path = os.path.join(OUT, "kimi", safe(title or sid) + "-" + uniq + ".md")
        n = 2
        while os.path.exists(path):
            path = os.path.join(OUT, "kimi", safe(title or sid) + "-" + uniq + f"-{n}" + ".md")
            n += 1
        L = [f"# {title or '(无标题)'}", "", f"> Kimi Code 会话 {sid}｜{len(turns)} 条", ""]
        for role, txt, kind in turns:
            if role == "tool":
                L += ["## 🔧 工具", "", txt, ""]
            elif role == "user":
                L += ["## 🧑 我", "", txt, ""]
            elif kind == "think":
                L += ["<details><summary>思考过程</summary>\n", txt, "\n</details>\n"]
            else:
                L += ["## 🤖 Kimi", "", txt, ""]
        open(path, "w", encoding="utf-8", newline="\n").write("\n".join(L))
        idx.append({"tool": "kimi", "title": title or "(无标题)", "id": sid,
                    "messages": len(turns), "file": os.path.basename(path)})
        print(f"  Kimi  [{len(idx):>2}] {(title or '(无标题)')[:30]:<32} {len(turns):>4} 条")
    return idx


def main():
    os.makedirs(OUT, exist_ok=True)
    z = zcode_export()
    k = kimi_export()
    json.dump(z + k, open(os.path.join(OUT, "_index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n完成：ZCode {len(z)} / Kimi {len(k)} -> {OUT}")


if __name__ == "__main__":
    main()
