---
name: skill-doctor
description: 体检本机 skill 的健康状况：frontmatter 结构、name/description 规范、跨目录重名与描述雷同、SKILL.md 死链与缺失的 scripts、INDEX.md / skill-catalog.json 索引一致性，并用 DSH 会话日志算「装了从没用过 / 机会多但触发少 / 每轮都在付上下文成本却几乎不用」。当用户说「体检 skill」「skill 有没有问题」「哪些 skill 白装了」「skill 索引对不上」「定时审阅 skill」时使用。只读，不改任何 skill 文件。
metadata:
  type: skill
---

# skill-doctor

对 `~/.claude/skills`（以及 `~/.agents/skills`、`<DSH_HOME>/skills`）里的 skill 做两类体检：
**结构能不能用**、**装了有没有在干活**。

## 一、跑

```powershell
$env:DSH_HOME = 'D:\github_project\ZhaoWen_GitHub维护\dsh\home'
$S = "$env:USERPROFILE\.claude\skills\skill-doctor\scripts\doctor.py"

python $S                                  # 全量（结构 + 使用统计，扫 300+ 会话约 1 分钟）
python $S --no-usage                       # 只做结构检查，秒出
python $S --json out.json                  # 附带机器可读结果
python $S --repo "D:\path\to\zhaowen-skill" # 顺带校验仓库的 skill-catalog.json
```

退出码：有 `fail` 级问题返回 1，否则 0（适合挂定时任务）。

## 二、查什么

| 类别 | 检查 | 级别 |
|---|---|---|
| 结构 | 目录里有 `SKILL.md`；有 YAML frontmatter；有 `name` / `description` | fail |
| 规范 | `name` 与目录名一致、只含小写字母数字 `._-` | warn |
| 规范 | `description` 太短（<40 字）或太长（>1200 字，每轮都付上下文） | warn |
| 规范 | 描述里没有中文——中文提问可能匹配不到（英文专用 skill 可忽略） | warn |
| 重复 | 同名但内容不同；两个 skill 描述相似度 > 0.85 | warn |
| 引用 | `SKILL.md` 里的相对链接指向不存在的文件 | warn |
| 引用 | 正文点名的 `scripts/xxx.py`、`references/xxx.md` 不存在 | warn |
| 索引 | 装了但没登记进 `~/.claude/skills/INDEX.md`；登记了但目录没了 | warn |
| 索引 | 仓库 `skill-catalog.json` 漏登记 / 指向不存在的路径 | warn |
| 使用 | 从未触发、触发率 <30%、每轮成本高却几乎不用 | 报告表 |

使用统计来自 `@zhuobichen/dsh-capability-audit` 的 `scan.js` / `aggregate.js`（纯 ESM，可离线跑），
由 `scripts/usage_probe.mjs` 调起。它算的「机会」是**关键词推断**，不是真的漏调用——看到低触发率先看例句再决定改描述。

## 三、坑

1. **同一个 skill 常被两个根共享**（`~/.claude/skills/agently-mail` 是指向 `~/.agents/skills/...` 的软链）。
   脚本按 `realpath` 去重，不会把它报成"重名"。
2. **没有中文的描述会被标出来**，但这是启发式：`browser-skill`、`cnki-*` 这类面向英文场景的可以长期忽略。
3. 使用统计要读会话日志，**大库会慢**（本机 345 个会话约 1 分钟）。定时任务里建议给 `--no-usage` 的频率高一些、
   带统计的放周任务里。
4. 只读：不会改 `SKILL.md`、不会动 `INDEX.md`。要修得按报告手动改。

## 四、和别的工具的分工

| 想做 | 用 |
|---|---|
| skill 结构 / 索引 / 使用率体检 | 本 skill |
| MCP server 体检（能不能起、握手、延迟） | `mcp-doctor` |
| 一次性看全部能力使用情况（含原生工具） | DSH 里的 `dsh_capability_audit` 工具 |
