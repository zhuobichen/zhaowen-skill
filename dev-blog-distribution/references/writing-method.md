# 写之前先定写法：technical-writing

出处：[richtabor/agent-skills · skills/technical-writing](https://github.com/richtabor/agent-skills/tree/main/skills/technical-writing)。
2026-12-08 按它重写过一篇 Agent 主题长文（旧稿 6238 字 → 新稿 2092 字），下面的数字都是从那次实践里量的。

## 它解决什么

技术稿最容易写成两种废稿：一种是流水账（做了什么、改了哪个文件），一种是通稿（虽然但是、赋能闭环）。
这套方法的杀手锏只有一句：**先加载「不要写成什么样」，再分析代码库搞清楚「实际是怎么做的」，最后才动笔。**

顺序不能换。先写再套规则，等于给通稿做美容。

## 四步

### 1. 先加载两份指南

- **反模式清单**（本文件第 3 节）——什么是 AI 腔。**冲突时它优先**，任何风格选择都得让路。
- **风格指南**——什么是你自己的声音：第一人称、短段落、钩子开场、一句收尾。

### 2. 去代码里挖，不要从文档复述

`git log --oneline -10` 看最近动了什么，然后读实现文件，把**真实行号**记下来。

判据：写进稿子的技术细节，必须能指到 `file:line`。指不到，说明你其实不知道它怎么跑的。

README 和 docs 只能用来定位，不能当素材。文档写的是「设计意图」，代码写的是「实际行为」，两者经常不一致，而不一致的那一处通常就是全文最值钱的部分。

### 3. 定结构

不是模板，是骨架：

钩子（有张力的那句话）→ 它是什么（2 到 3 句）→ 为什么值得做 → 怎么做的（含失败）→ 还没想清楚的部分

标题：3 到 7 个词，只给暗示不给结论。「越删越好用的 Agent」可以，「我如何用五步改造 Agent 架构」不行。

### 4. 写完先自查，再交

跑 `scripts/check_style.py`，看三项硬指标：

| 指标 | 阈值 | 说明 |
|---|---|---|
| 句长标准差 | ≥ 10 字 | 低于 10 说明通篇一个节奏，AI 味最重的一项 |
| em dash `——` | 0 | 反模式明令禁止 |
| 末节占比 | ≤ 15–20% | 超过就是总结腔 |

再人工看两件脚本测不出来的：连续三个句子是否同一个开头；有没有「不是X，而是Y」的反转句。

## 长度

| 类型 | 词数 | 中文字数参考 |
|---|---|---|
| 单点更新 / 公告 | 400–600 | 800–1200 |
| 中等技术走查 | 600–900 | 1200–1800 |
| 架构深挖 | 900–1200 | 1800–2500 |

**宁短勿长。** 500 词能说清的事，不要撑到 800。删掉填充、合并薄节、说完就停。

代码片段 5–15 行，只留能说明决策的那几行。

## 反模式清单

### 高确定性 AI 词（英文）

delve / showcase / underscore / intricate / meticulous / commendable / realm / pivotal / noteworthy / versatile / robust / seamless / invaluable / groundbreaking / multifaceted / bespoke / unprecedented / transformative

### 抽象名词（换成具体的）

journey / tapestry / landscape / beacon / endeavor / testament / symphony / kaleidoscope / interplay / nuance / facet / prowess / treasure trove

### 抽象动词（换成直接的）

embark / illuminate / harness / foster / navigate / leverage / unravel / transcend / resonate / catalyze / unleash / unlock / elevate

### 副词（削弱语气，删）

profoundly / remarkably / notably / crucially / innovatively / methodically / tirelessly

### 骑墙与限定词

may / might / could / possibly / potentially / likely / "it is likely that" / "research suggests" / "studies show"

以及 very / quite / rather / somewhat / extremely / particularly / fairly / highly / significantly / absolutely / completely

### 生硬过渡

furthermore / moreover / additionally / "it's important to note that" / "it's worth noting" / "that being said" / "with this in mind" / firstly / secondly / lastly

### 公文句式

- **em dash（`—`）**：不用。换成逗号、句号或括号。
- **-ing 收尾**：`...ensuring success` / `...highlighting growth` 这类尾巴删掉。
- **"not only... but also"**：改成自然表达。
- **双形容词**：`innovative and comprehensive approach` 这类并列删掉。
- **「不是X，而是Y」**：直接说正面主张。反面版本 `It's not X. It's Y.` 同样禁止。

### 开头与结尾

不要用：In today's fast-paced world / 随着……的发展 / Have you ever wondered / 让我们深入 / Here's the thing / The truth is / 先说结论

不要用：In conclusion / 综上所述 / 总而言之 / Only time will tell / 展望未来

结尾控制在全文 15–20% 以内。一句能落地就别写一段。

### 节奏

- 句子长度要有起伏，短句只留给强调，别当默认。
- 段落 1–4 句，长短交错。
- 连续句子不要同一个开头。

## 中文落地怎么改

英文清单不能直接照搬，实测这五处最出效果：

| 病灶 | 改法 |
|---|---|
| `——` 满篇 | 拆分：前半句独立成句，或改括号。中文稿里 em dash 是 AI 腔最强的信号 |
| 「不是A，而是B」 | 删掉前半句，直接陈述 B |
| 「第一、第二、第三」 | 换成「一条是……另一条是……」或按因果串联 |
| 「值得注意/值得注意的是」 | 删。真值得注意就直接写那个事实 |
| 每段 3 句长度相近 | 插一句 7 字的短句，或把两句并成一句长句 |

保留的口语不动：「其实」「说白了」「躺在那儿」这类是声音，不是毛病。

## 交稿格式

```yaml
---
title: 越删越好用的 Agent
url: /agent-diet
category: 人工智能
tags:
  - Agent
  - 微信
---
```

- 文件名 `YYYY-MM-DD-slug.md`，slug 两个词以内
- 正文不重复 H1（标题在 frontmatter 里）
- 交稿时附：保存路径、标题、**引用的文件与行号**、字数

## 一个反面教材

同一篇稿子，旧版 6238 字 12 节、`——` 二十多处、结尾 5 段总结；按这套方法重写后 2092 字 7 节、`——` 0 处、结尾 3 句。

信息量没少，行号引用反而多了。删掉的都是「我做了什么」的复述和「这一节说明什么」的元叙述。
