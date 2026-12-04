# -*- coding: utf-8 -*-
"""从 TraeWork CN（TRAE SOLO CN）导出会话 → markdown。

做法：CDP 连渲染进程 → 按标题 JS 点击左侧任务 → 校验首条用户消息已变 → 滚动收集全部消息。
只读：不发送消息、不改设置。

产出：trae_work_export/<序号>-<任务名>.md、_index.json
"""
import asyncio, json, os, re, sys, time, urllib.request

import aiohttp

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trae_work_export")

TITLES_JS = r"""
(() => {
  const out = [];
  document.querySelectorAll('[class*="taskItem"]').forEach(n => {
    if (/new-task|skills/i.test((n.className||'').toString())) return;
    const t = (n.textContent||'').replace(/\s+/g,' ').trim();
    if (t && t.length < 90 && !out.includes(t)) out.push(t);
  });
  return out;
})()
"""

SCROLL_LIST_JS = r"""
(dy) => {
  const el = [...document.querySelectorAll('[class*="task-list-scroller"],[class*="task-list-body"]')]
    .filter(n => n.scrollHeight > n.clientHeight + 10)[0];
  if (!el) return null;
  el.scrollTop += dy;
  return { top: el.scrollTop, h: el.scrollHeight, c: el.clientHeight };
}
"""

CLICK_JS = r"""
(title) => {
  const items = [...document.querySelectorAll('[class*="taskItem"]')]
    .filter(n => (n.textContent||'').replace(/\s+/g,' ').trim() === title);
  if (!items.length) return 'NOT_FOUND';
  const el = items[items.length - 1];
  el.scrollIntoView({block:'center'});
  el.click();
  return 'OK';
}
"""

HEADER_TITLE_JS = r"""
(() => {
  const n = document.querySelector('[class*="taskName"], [class*="task-name"]');
  return n ? (n.textContent || '').trim() : '';
})()
"""

FIRST_USER_JS = r"""
(() => {
  const n = document.querySelector('[data-role="user"]');
  return n ? (n.innerText||'').trim().slice(0, 80) : '';
})()
"""

COLLECT_JS = r"""
(() => {
  const out = [];
  document.querySelectorAll('[data-role][data-message-id]').forEach(n => {
    const role = n.getAttribute('data-role');
    const id = n.getAttribute('data-message-id');
    const idx = parseInt(n.getAttribute('data-message-index') || '-1', 10);
    // 虚拟列表里未绘制的节点 innerText 为空，退回 textContent（含未渲染文本）
    let txt = (n.innerText || '').trim();
    if (!txt) txt = (n.textContent || '').trim();
    if (!txt) return;
    out.push({ role, id, idx, text: txt });
  });
  return out;
})()
"""

SCROLL_MSG_JS = r"""
(ratio) => {
  const el = [...document.querySelectorAll('[class*="scroller"]')]
    .filter(n => n.scrollHeight > n.clientHeight + 20)
    .sort((a,b) => b.scrollHeight - a.scrollHeight)[0];
  if (!el) return null;
  el.scrollTop = Math.round((el.scrollHeight - el.clientHeight) * ratio);
  return true;
}
"""


def target_ws():
    d = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/list", timeout=10).read().decode())
    for t in d:
        if t.get("type") == "page":
            return t["webSocketDebuggerUrl"]
    raise SystemExit("找不到页面（TRAE 是否以 --remote-debugging-port=9222 启动？）")


class C:
    def __init__(self, ws):
        self.ws, self.mid = ws, 0

    async def send(self, method, params=None, timeout=60):
        self.mid += 1
        mine = self.mid
        await self.ws.send_json({"id": mine, "method": method, "params": params or {}})
        while True:
            m = await asyncio.wait_for(self.ws.receive_json(), timeout=timeout)
            if m.get("id") == mine:
                return m.get("result", {})

    async def ev(self, expr, timeout=60):
        r = await self.send("Runtime.evaluate", {"expression": expr, "awaitPromise": True,
                                                 "returnByValue": True,
                                                 "timeout": int(timeout * 1000)}, timeout=timeout + 15)
        if "exceptionDetails" in r:
            raise RuntimeError(json.dumps(r["exceptionDetails"], ensure_ascii=False)[:300])
        return (r.get("result") or {}).get("value")


def safe_name(s, i):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", s).strip("_ .")[:60] or "task"
    return f"{i:02d}-{s}"


async def all_titles(c):
    seen = []
    for _ in range(8):
        for t in (await c.ev(TITLES_JS) or []):
            if t not in seen:
                seen.append(t)
        r = await c.ev(f"({SCROLL_LIST_JS})(400)")
        await asyncio.sleep(0.5)
        if not r or r["top"] + r["c"] >= r["h"] - 2:
            break
    return seen


async def harvest(c):
    msgs = {}
    for _ in range(4):
        before = len(msgs)
        for ratio in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
            await c.ev(f"({SCROLL_MSG_JS})({ratio})")
            await asyncio.sleep(0.8)
            for m in (await c.ev(COLLECT_JS) or []):
                k = m["id"]
                if k not in msgs or len(m["text"]) > len(msgs[k]["text"]):
                    msgs[k] = m
        if len(msgs) == before:
            break
    return sorted(msgs.values(), key=lambda m: (m["idx"] if m["idx"] >= 0 else 10**6, m["id"]))


async def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    os.makedirs(OUT, exist_ok=True)
    index = []
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(target_ws(), max_msg_size=0) as ws:
            c = C(ws)
            await c.send("Runtime.enable")
            titles = await all_titles(c)
            print(f"任务 {len(titles)} 个")
            for i, title in enumerate(titles):
                if only and only not in title:
                    continue
                prev = await c.ev(FIRST_USER_JS)
                r = await c.ev(f"({CLICK_JS})({json.dumps(title, ensure_ascii=False)})")
                if r != "OK":
                    print(f"  [{i}] 点不到：{title[:30]}")
                    continue
                # 判定已切换：标题栏等于目标，或首条用户消息变了
                switched = False
                for _ in range(15):
                    await asyncio.sleep(1)
                    hdr = (await c.ev(HEADER_TITLE_JS) or "").strip()
                    cur = await c.ev(FIRST_USER_JS)
                    if hdr == title.strip() or (cur and cur != prev):
                        switched = True
                        break
                if not switched:
                    print(f"  [{i}] 未切换：{title[:30]}（跳过，避免抓到别人的内容）")
                    continue
                msgs = await harvest(c)
                if not msgs:
                    print(f"  [{i}] 无内容：{title[:30]}")
                    continue
                path = os.path.join(OUT, safe_name(title, i) + ".md")
                lines = [f"# {title}", "",
                         f"> 来源：TraeWork CN 本地任务（第 {i} 项）｜导出 {time.strftime('%Y-%m-%d %H:%M')}",
                         f"> 消息数 {len(msgs)}", ""]
                for m in msgs:
                    lines += ["## 🧑 我" if m["role"] == "user" else "## 🤖 TraeWork", "",
                              m["text"].strip(), ""]
                open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
                index.append({"index": i, "title": title, "messages": len(msgs),
                              "file": os.path.basename(path)})
                print(f"  [{i}] {title[:34]:<36} {len(msgs):>3} 条")
    json.dump(index, open(os.path.join(OUT, "_index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"\n完成 {len(index)} 个 -> {OUT}")


asyncio.run(main())
