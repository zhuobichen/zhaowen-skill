---
name: mcp-doctor
description: '体检本机 MCP server：从 DSH profile 的 cordis 配置（含插件包与 link: 本地包）枚举 server，解析 `process.env.X` 与 .env 判缺密钥，静态查 command/args/cwd/header，`--probe` 真起进程走 MCP initialize → initialized → tools/list（并发、带 stderr、超时杀进程树），并叠加使用健康度。带 --selftest（6 个假 server：好的能过、挂能抓、禁用不误报）、--baseline、--fail-on、--jobs。当用户说「MCP 体不健康」「哪个 MCP 挂了」「MCP 起不来 / 超时」「定时审阅 MCP」时使用。只读，不打印密钥。'
metadata:
  type: skill
---

# mcp-doctor

MCP 的问题分三层：**配置写错（起不来）**、**能起但不好用（慢/脏）**、**常年不用**。三层都查。

## 一、跑

```powershell
$env:DSH_HOME = 'D:\github_project\ZhaoWen_GitHub维护\dsh\home'
$S = "$env:USERPROFILE\.claude\skills\mcp-doctor\scripts\doctor.py"

python $S --selftest                    # 先验工具本身（6 个假 server）
python $S                               # 静态 + 使用统计（快）
python $S --probe --jobs 3              # 真握手；并发 3，默认 25s/个
python $S --probe --only weflow,aram-mayhem   # 只探这几个
python $S --baseline last.json --json new.json # 与上周比对
python $S --fail-on warn                # 有警告也返回 1
```

探活会真的启动进程：`pinky`、`todesk` 这类 GUI 程序建议用 `--only` 排除。

## 二、配置从哪读

| 来源 | 例子 |
|---|---|
| profile 的 `cordis.yml` / `cordis.patch.yml` | aram-mayhem、cloudflare、pinky |
| 插件包自带的 `node_modules/@scope/pkg/cordis.patch.yml` | 多数 `@zhuobichen/*` |
| `package.json` 里 `link:` 的本地包 | `@local/dsh-tencent-docs-mcp`、`@local/dsh-weflow-mcp` |

本机 14 个 server，其中 4 个 `disabled: true`（tencent-cos / tencent-ima / tencent-tat / tencent-qqmail-full）。

## 三、逻辑矛盾（v3 新增）

| 类型 | 判定 | 为什么算矛盾 |
|---|---|---|
| `server-duplicate` | 同一个 `serverName` 有多份声明且 `transport/command/args/disabled` 不同 | 谁生效取决于 patch 顺序，等于配置有歧义 |
| `server-enabled-conflict` | 同名声明里一份 enable、一份 `disabled: true` | 实际是否启动说不清 |
| `transport-conflict` | `stdio` 却配了 `url`；或 `http(s)` 却配了 `command/args` | 字段与传输方式互斥 |
| `env-conflict` | 同一 env 变量在两个 server 上是不同**字面值**（都写 `process.env.X` 不算） | 同一个名字两套含义，迟早踩坑 |
| `tool-collision` | 两个 server 暴露同名工具（需 `--probe`） | 调用时无法确定打到哪个 |

跨 profile（web / headless）的同名声明也会合并进 `decls` 一起比——
同 specs 的重复声明不算问题（本机就有 5 个 server 在两个 profile 各声明一次，spec 相同）。

## 四、查什么（配置）


| 类别 | 检查 | 级别 |
|---|---|---|
| 静态 | `command` 绝对路径不存在 / 不在 PATH | fail |
| 静态 | `args` 里本地脚本路径不存在 | fail |
| 静态 | `transport=http(s)` 但 `url` 不是 http(s) | fail |
| 静态 | `env` / `header` 引用 `process.env.X` 但 .env 与环境变量里都没有 | fail |
| 静态 | `env` / `header` 解析后为空；名字像密钥但 <8 字符 | warn |
| 静态 | `cwd` 不存在；transport 值不认识 | warn |
| 探活 | `initialize` 超时 / 进程提前退出 / 协议报错 / `tools/list` 失败 | fail |
| 探活 | 成功记 `延迟ms / 工具数`，并回填 `protocolVersion` | 报告 |
| 使用 | 成功率 <90%、p95 慢、几十天没用 | 报告表 |

**已禁用的 server**：配置问题一律降级成 `info`（`env-missing-disabled`），探活跳过并标「已禁用」。
不这么做的话，4 个禁用 server 会持续刷 4 条 fail，周报就没人看了。

## 五、五个真坑（都是实测）

1. **`!!js process.env.X` 不是普通字符串**。`yaml.safe_load` 直接炸；给 `SafeLoader` 注册通配构造器后
   拿到的是字面量 `process.env.X`，**必须再解析**，否则缺密钥会被当成"有值"放过去（v1 就是这个假阴性）。
   现在会读 `<DSH_HOME>/.env` + 进程环境，缺了报 `env-missing`。
2. **server 不一定在 profile 的 patch 里**。腾讯那套和 weflow 是 `link:` 进 `package.json` 的本地包。
3. **探活失败要带 stderr**。只看超时无法区分"启动崩了"和"协议不对"，现在附 stderr 末尾 3 行。
4. **超时要杀进程树**。Windows 上 `proc.kill()` 留下子进程，会一直占着端口/CPU；现在用 `taskkill /T /F`。
5. **`disabled: true` 的 server 不是故障**。见上节。

## 六、自检覆盖什么

`--selftest` 会真的起 6 个假 server，验证：

| 样本 | 期望 |
|---|---|
| `good` | 握手成功、`tools/list` 2 个工具 |
| `hang` | `probe-timeout` |
| `crash` | `probe-startup`（进程提前退出） |
| `notools` | `probe-tools-fail`（`tools/list` 报错） |
| `missing-env` | `env-missing` 且为 fail |
| `disabled` | 缺变量降级为 `env-missing-disabled`（info） |

工具改过之后先跑它；PASS 再信报告。

## 七、分工

| 想做 | 用 |
|---|---|
| MCP 配置 / 握手 / 延迟 | 本 skill |
| skill 结构 / 索引 / 使用率 | `skill-doctor` |
| 会话里一次性看全部能力 | `dsh_capability_audit` |
