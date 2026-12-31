---
name: dsh-doctor
description: 'DSH 平台层体检 + 三源综合评分：查本地版本 vs npm 最新、web host 存活、cordis 配置里的明文密钥（red flag）、link: 依赖目标、会话日志帧结构（DSH 拒载的 corrupt 判定）、workspace registry 悬挂、定时任务僵尸（target 会话没了/脚本路径没了）、磁盘卫生；再把 platform + skill-doctor + mcp-doctor 三份 JSON 按 kgraph57/claude-code-doctor 的评分模型（burden=3H+1M+0.25L、A-E 等级、high 封顶 C、critical 强制 E）合成一份总分报告。当用户说「体检 DSH」「DSH 健康吗」「综合评分」「哪些会话坏了」「定时任务有没有僵尸」时使用。只读。'
metadata:
  type: skill
---

# dsh-doctor

三件套的**平台层** + **汇总器**。skill 归 `skill-doctor`、MCP 归 `mcp-doctor`，
DSH 本体（版本/宿主/配置/会话存储/定时任务/磁盘）归这里，最后合成一份带总评分的报告。

评分模型适配自 [kgraph57/claude-code-doctor](https://github.com/kgraph57/claude-code-doctor)
（MIT，10 域体检 + A-E 等级 + red flag 一票否决），域换成了 DSH 的对应物。

## 一、跑

```powershell
$env:DSH_HOME = 'D:\github_project\ZhaoWen_GitHub维护\dsh\home'
$env:PYTHONIOENCODING = 'utf-8'
$S = "$env:USERPROFILE\.claude\skills\dsh-doctor\scripts"
$D = "C:\Users\Administrator\个人管理\github-ops\reports\doctor"

# ① 平台体检（--no-net 跳过 npm 查询；约 30 秒，346 个会话全扫帧结构）
python "$S\dsh_platform.py" --json "$D\_platform.json"

# ② 另两个 doctor（各自带 selftest，先跑）
python "$env:USERPROFILE\.claude\skills\skill-doctor\scripts\doctor.py" --json "$D\_skill.json"
python "$env:USERPROFILE\.claude\skills\mcp-doctor\scripts\doctor.py" --probe --timeout 30 --json "$D\_mcp.json"

# ③ 汇总评分（--baseline 出「与上次相比」）
python "$S\checkup.py" --platform "$D\_platform.json" --skill "$D\_skill.json" --mcp "$D\_mcp.json" `
  --baseline "$D\_last-checkup.json" --out "$D\checkup.md" --json "$D\_checkup.json"
```

`checkup.py` 缺任一输入也能跑：没扫的域**不给分、不进均值**（不给默认 A）。

**DSH_HOME 一定要显式给**（或用 `--dsh-home`）。不给的时候脚本会在
`~/.dsh`、`~/.dsh-cc` 里挑会话最多的那份，但真实 home 常在别的盘（本机是
`D:\...\dsh\home`），候选列表根本发现不了；所以脚本会额外做两件事，别忽略：

- 候选不止一份 → `low`「还有哪份没审」
- 选中的 home 最近 7 天没写过会话 → `medium`「可能不是正在用的那份」，
  意思是**本次结论不适用于正在跑的那份 home**，重跑时补上 `DSH_HOME`。

会话计数同时认 `session.jsonl.zstd`（老安装）和 `session.v4.jsonl.zstd`（现行）。

## 二、平台层查什么

| 域 | 检查 | 级别 |
|---|---|---|
| 安装与版本 | toolchain 里 dsh 版本 vs npm `dist-tags.latest`（离线容忍，查不到不扣分） | medium |
| 宿主进程 | 127.0.0.1:3080 是否在听（没开 DSH 时跑体检属正常，只记 low） | low |
| 配置与密钥 | cordis*.yml 里字面量密钥（**critical/red flag**）；`.bak` 沉积 >6；`link:` 依赖目标不存在（high） | 混合 |
| 会话存储 | 每个 `session.v4.jsonl.zstd` 首帧必须是**单独一行 header**（DSH 硬约束，违反即拒载）；空文件；header type 异常；registry 悬挂条目；>100MB 巨大会话 | high/medium |
| 定时任务 | active 任务 target 会话已不存在（僵尸）；prompt 里 Windows 绝对路径的 .py/.ps1/.js 脚本不存在 | high/medium |
| 磁盘卫生 | DSH_HOME 各目录体积；>5GB 告警；>14 天的 `_backup*` / `_migrate_backup_*` 目录 | medium/low |

## 三、评分模型（照抄 kgraph57，别改公式否则 diff 断档）

```
burden = 3×high + 1×medium + 0.25×low
score  = max(5, 100 − 5×burden)
等级   A 95-100 / B 80-94 / C 55-79 / D 25-54 / E 0-24
覆盖   域内有 high → 该域最高 C；有 critical → 强制 E；任一域 E → 总分最高 C
总分   = 已测域均值
```

skill-doctor / mcp-doctor 的 issue 映射：`fail→high`、`warn→medium`、`info→low`；
skill 使用统计里 severity=high 的建议（never-used/costly-idle/trigger-mismatch）按 medium 计入。

## 四、误报治理（全部进了 --selftest）

自检用临时假 DSH_HOME 造 8 类故障 + 3 类负样本，`PASS` 才可信：

| 曾经的误报 | 根因 | 修法 |
|---|---|---|
| 337/346 会话"corrupt" | DSH 核心写的是**流式 zstd 帧（无 content-size）**，一次性 `decompress()` 必炸 | 改 `stream_reader`（停在帧边界、兼容两种帧） |
| 6 条"明文密钥" red flag | `secretIdEnv: TENCENTCLOUD_SECRET_ID` 是**环境变量名**不是密钥 | 键名 `Env` 结尾或值全大写下划线形态 → 跳过 |
| 1 条"僵尸脚本" | 正则把 `package.json` 截成 `package.js` | 扩展名后加 `(?![A-Za-z0-9])` |

## 五、坑

1. **脚本别命名 `platform.py`**——遮蔽 stdlib `platform`，zstandard 导入即炸（踩过，现名 `dsh_platform.py`）。
2. 明文密钥检查**只报文件+行号+键名，绝不打印值**；报告可以直接进邮件。
3. 会话帧检查只读每个文件前 64KB（首帧必在开头），346 个会话约 20 秒；不要全量解压。
4. `relay-provider.pending.yml` 这类 pending/临时配置也在扫描范围（它们同样可能带密钥）。
5. 版本查询走 `registry.npmjs.org`（`npm view` 在本机有 EPERM），8 秒超时，失败静默降级。
6. **selftest 的临时目录不能只靠系统 TEMP**：带写白名单的沙箱里（DSH 自己的 bash 工具、
   部分企业策略）系统 TEMP 一律 `Permission denied`，`tempfile.mkdtemp()` 直接抛错，
   自检会被误判成 FAIL。现按 `TEMP → $DSH_HOME → cwd` 依次退，跑完 `rmtree` 清理。

## 六、分工

| 想做 | 用 |
|---|---|
| DSH 平台层 + 三源总评分 | 本 skill |
| skill 结构/索引/使用率 | `skill-doctor` |
| MCP 配置/握手/延迟 | `mcp-doctor` |
| 会话内容检索导出 | `dsh-session-viewer` |
