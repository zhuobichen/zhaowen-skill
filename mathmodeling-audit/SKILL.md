---
name: mathmodeling-audit
description: 数学建模竞赛交付前的审计与校验，兼方法选择。当用户要检查论文数值一致性、结果提交表反算、陈旧数值残留、论文结构完整性（图注/表注/编号/表格列数），或在交稿前问「这稿能不能交 / 数对不对 / 有没有前后矛盾」，或不确定该用哪个模型/方法时使用。配套 mathmodeling MCP 工具（20 个）：审计类 audit_claims / scan_stale / scan_orphan_numbers / verify_tables / audit_paper_structure / validate_paper_format / audit_paper；能力类 normalize_paper / extract_pdf_text / export_paper / run_python / search_papers / web_search / search_knowledge / index_knowledge；知识库 wiki_search / wiki_read / wiki_index / wiki_lint。
---

# 数模交付审计

这份 skill 解决一个问题：**论文里的每个数，凭什么是对的。**

不是"再读一遍"，是逐项对着独立权威来源核对。读完一遍能发现的错，人早发现了；
真正留下来的错，是"每一处单看都合理、两处放一起才矛盾"的那类。
这类错只能靠机械比对抓。

---

## 零、不确定时先查知识库

本机有一套**双链路**知识库，一个入口 `search_knowledge`：

| link | 给什么 | 什么时候用 |
|---|---|---|
| `rag`（默认） | 跨文档找**片段**（197 页 wiki + docs + skills） | 记得某处提过某个坑、某个数 |
| `wiki` | 按概念名拿**整页**（定义/适用场景/要点/相关概念/出入链） | 这是什么东西、什么时候会翻车 |
| `all` | 两者 + `linked_pages` | 不确定该查哪边 |

另有 `wiki_read(页名)` 读整页、`wiki_index()` 列全部页、`wiki_lint()` 体检。

**先查再动手的典型场景**：

- 不确定该用哪个模型 → `wiki_search("评价类题")` 或 `wiki_read("方法总览")`
- 想知道某方法什么时候会翻车 → 读它的「要点」段（那里写的是判据，不是步骤）
- 记得踩过某个坑 → `search_knowledge(..., link="rag")`，命中片段会带 `wiki_page` 字段

**已知事故清单在 [`references/errors.md`](references/errors.md)**：A–F 六类（判据取错参照物、幂等性、交付物静默降级、
陈旧数值、表格列数、题目摄入的坑），每条都来自 2022 A 题 / 2022 B 题 / 2026 研赛 D 题的真实跑批，
不是编出来的清单。遇到"改了又改还是不对"时先翻它。

**返回里 `weak=true` 就换词重查**——那表示首个命中低于 0.5，属于弱相关，
别把它当答案用。实测相关内容多在 0.6–0.85。

---

## 一、六条铁律

违反任何一条，这次审计就白做了。

1. **权威值必须独立于论文。**
   权威值来自 `out_*.json`、`logs_*.txt`、结果提交表、手算或代码重跑——
   **绝不能从论文里抄。** 用论文自己的数当权威值，等于自己证明自己对。

2. **`unknown` 不是通过。**
   工具返回 `unknown` 表示**没检查成**（文件读不到、权威值缺、表名列名错）。
   它按不通过处理。要么补上输入重跑，要么在交付说明里写明"这一项没验"。

3. **数要按值比，不按字面量比。**
   `7.280` 与 `7.28` 是同一个数，`36` 与 `36.0` 同理。
   工具已内置数值等价；如果你手写核对，别在这上面误报。

4. **旧值出现 ≠ 残留。**
   订正叙述里必须提到旧值（"由 10064 订正为 8188"）。
   只有**上下文不构成订正/对比**的旧值，才是残留。

5. **先跑再改。**
   审计结果没出来之前不改论文。否则你改的那处，下一轮又成了"没验过"。

6. **报告要能指到行。**
   每条 FAIL 都要给出「论文里的哪句话 / 表里的哪一行」。
   只说"有几处不一致"的审计，等于没审。

---

## 二、流程

### 第 1 步 · 定权威值

从**计算产物**里取，不从论文里取。典型来源：

| 指标 | 权威来源 |
|---|---|
| 架次数 / 完成时间 / 能耗 | 求解脚本的 `out_*.json`、结果提交表 |
| 覆盖率 / 缺口数 / 违约数 | 校验脚本的 `logs/*.txt` |
| 下界 / 理论极值 | 单独的下界计算脚本 |
| 论文里引用的外部数据 | 题目附件（xlsx / DEM），重新读一遍 |

每个数记成一条 claim：

```json
{"label": "问题二架次数", "expect": "36", "authority": "36", "note": "out_q2.json n_sorties"}
```

`expect` 是论文里**应当出现**的表述，`authority` 是权威值。
两者不等时工具报 FAIL——那正是"论文和计算打架"。

### 第 2 步 · 建旧值映射

凡是这一轮改过的数，都进 pairs：

```json
{"old": "10064", "new": "8188", "note": "Q2 排程优化后",
 "allowed_patterns": ["订正|修正|此前|由\\s*10064"]}
```

`allowed_patterns` 是这个工具唯一需要你想清楚的地方：
把"合法的旧值出现"（订正叙述、对比表、变更记录）写成正则，其余一律当残留。
**不写就等于零容忍**——宁可多报一条让你看一眼。

### 第 3 步 · 跑

```text
audit_paper(paper_path="交付/paper.md", claims=[...], pairs=[...])
verify_tables(workbook_path="交付/结果提交表.xlsx", rules=[...])
audit_paper_structure(md_path="交付/paper.md", docx_path="交付/paper.docx")
validate_paper_format(md_path="交付/paper.md", work_dir="交付/")
```

需要修的时候才用能力类工具（它们返回 `{ok, ...}`，不是三态）：

```text
normalize_paper(md_path="交付/paper.md")      # 看它改了什么，自己决定要不要落盘
export_paper(task_id="...", fmt="docx")       # 导出并校验 res.md 没被改写
```

第三行查的是"交付物有没有残废"：占位符残留、图注数 ≠ 图数、图号/表注/标题撞号、
表格列数超出 A4 纵向、docx 里的表格数少于 md。

**顺序有讲究**：先结构后数值。结构坏了（比如表格变占位符），数值审计读的也是坏文本。

### 第 4 步 · 处理三态

| 结论 | 动作 |
|---|---|
| `pass` | 不动 |
| `fail` | 改论文/改表，或改权威值（若权威值本身错），然后**重跑** |
| `unknown` | 补输入重跑；确实无法验的，写进交付说明，不许当 pass |

**改完必须重跑。** 报告和论文的版本错开一天，就等于没有报告——
本仓库里就出过这事：`logs/audit_paper.txt` 说 28 项全对，
而一天后重构过的论文里丢了 3 个关键数（中继能耗 7.280、K=2 最优完成 10881、K=3 最优完成 11829）。

---

## 三、`verify_tables` 的七种规则

```text
coverage    某列覆盖全集且不重复   {"type":"coverage","sheet":"Q1","column":"货箱编号","universe_count":80}
unique      无重复                 {"type":"unique","sheet":"Q1","columns":["货箱编号"]}
row_bound   逐行比较               {"type":"row_bound","sheet":"Q1","lhs":"总质量（kg）","op":"<=","rhs_value":100}
cross_ref   取值在另一表某列       {"type":"cross_ref","sheet":"Q2_逐箱交付","column":"架次编号","ref_sheet":"Q2_运输架次","ref_column":"架次编号"}
count       行数/非空数等于        {"type":"count","sheet":"Q2_逐箱交付","expect":80}
enum        取值在集合内           {"type":"enum","sheet":"Q1","column":"机型编号","allowed":["A","B","C"]}
sum_bound   分组求和不超过上限     {"type":"sum_bound","sheet":"Q4","group_by":"K（2或3）","column":"中继无人机数","bound":{"2":2,"3":2}}
```

表名或列名写错 → `unknown`（不猜、不放行）。表确实可能不存在时给 `"optional": true`。

**引擎表达不了的**（本题专属的物流规则、需要重算的公式），不要硬塞进规则——
要么在求解脚本里算出结论再写成 `count`/`row_bound`，要么明说这一项本工具不覆盖。

---

## 四、写 claims 的常见错误

| 错误 | 后果 | 改法 |
|---|---|---|
| 权威值抄论文 | 永远 pass，审计失效 | 从 `out_*.json` 取 |
| 一个 claim 塞两个数（"36；8188"） | 匹配不到，误报 fail | 拆成两条 |
| 用 `substring` 查小数字 | `14` 命中 `141` | 数字用默认的按值匹配 |
| 把"约 90.6"写成 expect | 精确比对失败 | expect 写实际出现的表述，authority 写 90.58 |
| pairs 不写 `allowed_patterns` | 订正叙述被报成残留 | 把订正措辞写成正则 |
| 改完论文不重跑 | 报告与论文脱节 | 改完立即重跑，报告时间戳必须晚于论文 |

---

## 五、交付前的最后三问

1. **有没有 `unknown` 被当成 `pass`？** 逐条看 `blocked` 列表。
2. **报告和论文是同一版吗？** 比时间戳。
3. **表里的数、图上的数、正文的数，是同一批吗？**
   `audit_claims` 覆盖正文，`verify_tables` 覆盖表格，`audit_paper_structure` 覆盖
   「图注数 = 图数」与编号；但**图注写得对不对、图里画的是不是那组数据，仍需人看一遍**。

三问都过了，才算"可以交"。
