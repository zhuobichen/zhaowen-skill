---
name: skill-doctor
description: 体检本机 skill：frontmatter 结构（YAML 真解析）、name/description 规范、跨目录重名与描述雷同、SKILL.md 真文件引用是否存在、INDEX.md / skill-catalog.json 索引一致性，并用 DSH 会话日志算「装了从没用过 / 机会多但触发少 / 每轮付上下文成本却不干活」。带 --selftest（20 个假样本验证每条检查会响、正常样本不误报）、--baseline（周与周对比）、--fail-on（退出码策略）。当用户说「体检 skill」「哪些 skill 白装了」「skill 索引对不上」「定时审阅 skill」时使用。只读。
metadata:
  type: skill
---

# skill-doctor

回答两个问题：**结构能不能用**、**装了有没有在干活**。

## 一、跑

```powershell
$env:DSH_HOME = 'D:\github_project\ZhaoWen_GitHub维护\dsh\home'
$S = "$env:USERPROFILE\.claude\skills\skill-doctor\scripts\doctor.py"

python $S --selftest                       # 先验工具本身：11 个假样本必须全中、且不误报
python $S                                  # 全量（结构 + 使用统计，约 1 分钟）
python $S --no-usage                       # 只结构，秒出
python $S --repo "D:\…\zhaowen-skill"      # 顺带校验仓库 catalog
python $S --baseline last.json --json new.json   # 与上次比对（本周新增/已修好）
python $S --fail-on warn                   # 有警告也返回 1（默认只在 fail 时返回 1）
```

## 二、逻辑矛盾（v3 新增）

除了「结构对不对」，还会查「说法冲不冲突」。四类规则，都是可判定的文本模式，不做语义推断：

| 类型 | 判定方式 | 例子 |
|---|---|---|
| 归属循环 | 解析 `不要用于 T（用 B）`，若 B 也把 T 推回 A | A→B→A，trigger 时永远来回推 |
| 归属冲突 | 同一 T 被两个 skill 指给不同目标 | A 说 T 用 B，B 又说 T 用 C |
| 归属落空 | 指向的 B 描述里根本没有该主题 | 把「排版」指给一个只管写作的 skill |
| 指到不存在的 skill | `（用 X）` 里 X 不在已安装列表 | 可能是工具名，故降级为 info |
| 事实冲突 | 同一键在不同 skill 里取值不同（`DSH_HOME` / `PORT` / `CLI` / `NODE` 等白名单键） | 一个写 `D:\dsh\home`，另一个写 `~/.dsh` |
| 指令冲突 | 同一开关，一处「必须」一处「禁止」 | A 要求必须 `--apply`，B 禁止 `--apply` |
| 自身矛盾 | 自称「默认 dry-run」，却在正文用 `--apply` 且没强调显式开启 | 文档自相打架 |

支持的排除句形态（都实测过）：`不要用于：X（用 Y）`、`不用于 X(Y)`、`不要用于 X（那个用 Y skill）`。

**边界**：这是模式匹配不是理解语义。它抓不到"两个 skill 讲同一件事但流程不同"这种深层矛盾——
那需要人看，或者用 `--repo` 把两份 SKILL.md 摆一起对比。宁可少报，不可乱报。

## 三、查什么（结构）

| 类别 | 检查 | 级别 |
|---|---|---|
| 结构 | 有 `SKILL.md`；有可解析 YAML frontmatter；有 `name` / `description` | fail |
| 规范 | `name` 与目录名不一致（会影响安装识别） | warn |
| 规范 | `name` 不是 kebab-case（只是规范，不影响加载） | info |
| 规范 | `description` <40 字 / >1024 字（每轮都占上下文） | warn |
| 规范 | 描述没有「何时使用」线索（当用户…/Use when…） | warn |
| 规范 | 描述没有中文（只面向英文场景的可忽略） | info |
| 重复 | 同名但内容不同；描述重合 >0.85（3-gram Jaccard 与字符相似取大） | warn |
| 引用 | SKILL.md 里 `scripts/…` 等真文件引用不存在 | warn |
| 索引 | 装了没登记进 INDEX.md / 登记了目录没了 | warn |
| 索引 | 仓库 catalog 漏登记、指向不存在的 path 或 ui_metadata | warn |
| 索引 | 登记在 `materials[]` 的资料目录没有 `SKILL.md`（正常，不算缺技能）；反之长出 `SKILL.md` 或 path 不存在 | warn |
| 使用 | 从未触发、触发率 <30%、成本高却不干活 | 报告表 |

**级别语义**：`fail` = 会直接影响可用性；`warn` = 该修；`info` = 规范提示，可长期忽略。
`--fail-on fail`（默认）只看 fail，`warn` 连警告一起算。

## 四、误报是头号敌人（都进了 selftest）

第一版把下面这些全报成"死链"，噪音大到没法看。现在规则是「只查真文件引用」：

| 形态 | 判定 | 原因 |
|---|---|---|
| `[[主题名]]`、`[[笔记1]]` | **不查** | Obsidian 双链，不是 skill 目录里的文件 |
| `[['旧文本','新文本']]`（代码块内） | **不查** | JS 数组，被 `[[` 误匹配 |
| `` `references/xxx.md` `` | **不查** | 文档占位示例 |
| `[分类](../Categories/分类)` | **不查** | 指向 skill 目录之外，无法判定 |
| `` `scripts/doctor.py` ``（存在） | 不查 | 真引用且文件在 |
| `` `scripts/<name>.py` `` | **不查** | 尖括号是占位符 |

另外：fenced code block 会先剥掉；`../` 一律跳过；含 `xxx`/`<…>`/引号/中文标点的目标跳过。
正常样本（`good-skill`、`no-false-link`）在 selftest 里必须 **0 误报**。

## 五、用法要点

1. **先跑 `--selftest`**。工具改过之后先自检；只有 PASS 才信它的报告。
2. **周报用 `--baseline`**：每周把 JSON 存成 `last.json`，下次带 `--baseline last.json`，
   报告里会直接给「本周新增问题 / 已修好」，不用自己比对。
3. **同一个 skill 被两个根共享**（`~/.claude/skills/agently-mail` 是软链到 `~/.agents/skills/…`）
   按 realpath 去重，不会报重名。
4. 使用统计来自 `@zhuobichen/dsh-capability-audit` 的 `scan.js`/`aggregate.js`（纯 ESM，离线可跑），
   由 `scripts/usage_probe.mjs` 调起；「机会」是关键词推断，低触发率先看例句再改描述。
5. 只读：不改 `SKILL.md`、不动 `INDEX.md`。

## 六、编辑这个工具时的坑

- **别用 PowerShell 的 `Get-Content | Set-Content` 改它**。UTF-8 文件会被按 GBK 读坏且不可逆
  （v2 开发时就翻车一次，只能整份重写）。用编辑器的 UTF-8 写入。
- 新增检查必须同时加一条 selftest 样本，否则不许发版。

## 七、分工

| 想做 | 用 |
|---|---|
| skill 结构 / 索引 / 使用率 | 本 skill |
| MCP server 配置 / 握手 / 延迟 | `mcp-doctor` |
| 会话里一次性看全部能力 | DSH 的 `dsh_capability_audit` 工具 |
