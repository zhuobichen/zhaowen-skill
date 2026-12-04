---
name: mcp-doctor
description: 体检本机 MCP server：从 DSH profile 的 cordis 配置（含插件包与 link: 本地包）枚举所有 server，做静态检查（command 能否解析、args 里的本地路径、cwd、env/header 是否空），再用 --probe 真的起进程走 MCP initialize → initialized → tools/list，记延迟与工具数、分类超时与协议错误，并叠加使用健康度（失败率高 / 慢 / 久未使用）。当用户说「MCP 体不健康」「哪个 MCP 挂了」「MCP 起不来 / 超时」「定时审阅 MCP」时使用。只读：不改配置、不写 .env。
metadata:
  type: skill
---

# mcp-doctor

MCP 的问题有两类：**配置写错**（起不来）和**能起但不好用**（慢、脏、常年不用）。这个 skill 两类都查。

## 一、跑

```powershell
$env:DSH_HOME = 'D:\github_project\ZhaoWen_GitHub维护\dsh\home'
$S = "$env:USERPROFILE\.claude\skills\mcp-doctor\scripts\doctor.py"

python $S                                  # 静态 + 使用统计（快）
python $S --probe                          # 追加真实握手（慢：每个 server 起一次，默认 25s 超时）
python $S --probe --only weflow,aram-mayhem # 只探这几个
python $S --json out.json
```

退出码：有静态 `fail` 或探活失败返回 1，否则 0。

## 二、它从哪读配置

按顺序扫这些地方的 `@deepseek-ai/dsh-mcp-client` 条目：

1. `<DSH_HOME>/profiles/<web|headless>/cordis.yml` 与 `cordis.patch.yml`
2. `profiles/<p>/node_modules/@scope/pkg/cordis.patch.yml`（插件自带）
3. `profiles/<p>/package.json` 里 `link:` 指向的本地包（如 `@local/dsh-tencent-docs-mcp`、`@local/dsh-weflow-mcp`）

本机现在能枚举出 14 个 server（含 `tencent-docs` 这类 `streamable-http` + `headers.Authorization` 的远端 server）。

## 三、查什么

| 类别 | 检查 | 级别 |
|---|---|---|
| 静态 | `command` 是绝对路径但不存在 / 不在 PATH | fail |
| 静态 | `args` 里的本地脚本路径不存在 | fail |
| 静态 | `transport=http(s)` 但 `url` 缺失或不是 http(s) | fail |
| 静态 | `cwd` 不存在 | warn |
| 静态 | `env` / `headers` 值是空串（环境变量没配） | warn |
| 静态 | 名字像密钥的 env 但长度 <8 | warn |
| 探活 | `initialize` 超时 / 报错 | fail |
| 探活 | `tools/list` 超时 / 报错 | fail |
| 探活 | 成功后记 `延迟ms / 工具数`，异常慢也能看出来 | 报告 |
| 使用 | 成功率 <90%、p95 慢、几十天没用 | 报告表 |

## 四、坑（都是实测踩到的）

1. **配置里有 `!!js process.env.X` 这种自定义 YAML 标签**，`yaml.safe_load` 会直接抛错。脚本给 `SafeLoader`
   注册了通配构造器，把它当标量读——所以空值检查才有意义（没配的变量会显示为空串）。
2. **server 不一定写在 profile 的 patch 里**。腾讯那一套和 weflow 是 `link:` 进 `package.json` 的本地包，
   只看 `cordis.patch.yml` 会漏掉一半。
3. **探活会真的启动进程**：像 `uvx` / `npx` 首次会去下载，超时要放大；`--only` 先挑几个快的验证通路。
4. **不要打印 env 值**。脚本只报键名与"是否为空/过短"，报告和 JSON 里都不含密钥。
5. 远端 `streamable-http` server 不做 stdio 握手，只验 url/header；要验连通性得另走 HTTP，脚本暂不覆盖。

## 五、和其它工具的分工

| 想做 | 用 |
|---|---|
| MCP 配置/握手/延迟/使用率 | 本 skill |
| skill 结构 / 索引 / 使用率 | `skill-doctor` |
| 在 DSH 会话里一次性看全部能力（含原生工具） | `dsh_capability_audit` |
