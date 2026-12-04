# ZCode / Kimi Code 接入与迁移（原 zcode-kimi-integration）

> 2026-12-04 从独立 skill 并入 `agent-dialog_management`，原文未删改。

# ZCode / Kimi Code 接入与迁移

两个工具都是「Electron 外壳 + 本地服务 + SQLite/JSONL 存储」。共同规律：**界面显示什么，由它自己的登记决定，不是你把数据写对就会显示**。

## 通用方法（先看这个，能省几小时）

**不要猜字段，先扒它的 schema。** 顺序：

1. **找配置模板而不是逆向代码**：`<安装目录>/resources/config/**` 常带内置 provider/模板 JSON，比读压缩后的 JS 快一个数量级。
2. **扒 asar 找 zod schema**：ZCode/Kimi 的校验都在打包 JS 里，搜 `z.object` + 字段名（如 `providerRules`、`frames`）能直接拿到必填/可空/枚举。
3. **采样真实数据**：对它们的库/文件只读打开，把每种 type 的样本打出来，照抄形状。
4. **对副本先验证**：能写副本就绝不先碰真库。
5. 写别人的数据前：**备份 + 进程守卫 + 单事务**。

### 读 asar（Node，无需第三方库）

```js
import { readFileSync } from 'node:fs'
const buf = readFileSync('.../resources/app.asar')
const headerSize = buf.readUInt32LE(4)          // 头部 pickle 大小
const jsonSize   = buf.readUInt32LE(12)         // JSON 长度
const header = JSON.parse(buf.subarray(16, 16 + jsonSize).toString('utf8'))
const base = 8 + headerSize                      // 文件数据起点
// header.files 是树；每个文件的绝对位置 = base + entry.offset，长度 entry.size
```

压缩后的 bundle 是单行大文件：用 `indexOf(needle)` 切片打印上下文，比 grep 好用（不会刷屏）。别只扫 `.js`——`enc:v1`、`providerRules` 这些关键串可能就在某个被误命名的 chunk 里。

**搜索要含大文件**：`app.asar` 常有 300 MB+，按 8 MB 分块流式读，别一次性 `readFileSync` 判断"没有"。

---

## 一、ZCode 接第三方模型（DeepSeek 已实测）

### 配置落点

```
~/.zcode/v2/provider_config.json          ← provider 规则（用户级）
~/.zcode/v2/credentials.json              ← 凭证，值为 enc:v1: 加密串
<安装>/resources/config/provider/zcode-builtin.json   ← 内置模板（20+ 家，含 DeepSeek）
```

内置模板里 DeepSeek 长这样（**照抄，别自己编 baseUrl**）：

```json
{
  "templateId": "deepseek",
  "templateNameMap": { "zh-CN": "DeepSeek", "en-US": "DeepSeek" },
  "config": {
    "access": { "type": "api-key", "apiKeyManagementUrl": "https://platform.deepseek.com/api_keys" },
    "api": { "type": "anthropic-messages", "baseUrl": "https://api.deepseek.com/anthropic" },
    "builtinModelIds": ["deepseek-flash", "deepseek-v4-pro"],
    "logo": { "type": "builtin", "key": "deepseek" }
  }
}
```

注意两点：DeepSeek 走 **Anthropic 协议**端点（`/anthropic`，不是 `/v1`）；模型 id 用它模板里的（`deepseek-flash` / `deepseek-v4-pro`），能力规则也内置了（图片、reasoningLevel、maxOutputTokens 384k）。

### 规则 schema（从 bundle 里扒出来的）

```js
group 枚举      ["standard-personal", "zai-family", "bigmodel-family"]
api.type 枚举   ["anthropic-messages", "openai-chat-completions", "openai-responses"]
access          { type:"api-key"|"zhipu-coding-plan-api-key", apiKey?, apiKeyManagementUrl? }
providerRules[] { providerId, templateId?, providerName?, enabled?, config }
                config.group 必填且 ∈ {zai-family, bigmodel-family}；standard-personal 是"自定义"分支
自定义 provider  config = { group:"standard-personal", logo?, access?, api?, personalModelIds?, modelOrder?, visibility? }
```

**坑（实测）**：只写 provider 不写 `personalModelIds`，UI **完全不显示**这一组，而且不报错。必须给模型列表。

### 可用的手工配置（**实测可用**：ZCode 重启后能选到 DeepSeek 并正常对话）

```json
{
  "schemaVersion": 1,
  "config": {
    "providerConfigRules": {
      "providerRules": [{
        "providerId": "deepseek",
        "templateId": "deepseek",
        "providerName": "DeepSeek",
        "enabled": true,
        "config": {
          "group": "standard-personal",
          "logo": { "type": "builtin", "key": "deepseek" },
          "access": { "type": "api-key", "apiKey": "<sk-...>",
                      "apiKeyManagementUrl": "https://platform.deepseek.com/api_keys" },
          "api": { "type": "anthropic-messages", "baseUrl": "https://api.deepseek.com/anthropic" },
          "personalModelIds": ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner"],
          "visibility": "visible"
        }
      }]
    },
    "modelConfigRules": { "providerModelRules": [], "manualProviderModelRules": [] },
    "defaultModelSelection": { "providerId": "account:zai-individual-coding-plan", "modelId": "glm-5.3-flash" }
  }
}
```

写完先备份 `provider_config.json.bak`；ZCode 退出时**不会**重写这个文件（实测），所以可以离线改。

### 凭证加密（`enc:v1:`）——能自己算

```js
const PREFIX = 'enc:v1:', ALGO = 'aes-256-gcm', IV_LEN = 12, TAG_LEN = 16
const SECRET_ENV = 'ZCODE_CREDENTIAL_SECRET'
secret = process.env[SECRET_ENV] ?? `zcode-credential-fallback:${process.platform}:${os.homedir()}:${os.userInfo().username}`
key    = sha256(secret)                       // 32 字节
密文    = PREFIX + b64url(iv) + '.' + b64url(authTag) + '.' + b64url(ciphertext)
```

所以同一用户/同一机器下**可以生成合法密文**。但优先用 `config.access.apiKey` 明文字段——它被 schema 接受，不用碰凭证库。

---

## 二、ZCode 会话存储（迁移用）

```
~/.zcode/cli/db/db.sqlite     ← 权威数据
表：session / message / part / session_entry / session_input /
    session_target / todo / model_usage / tool_usage / workflow_*
```

```js
// 只读打开（Node 24 内置）
import { DatabaseSync } from 'node:sqlite'
const db = new DatabaseSync(path, { readOnly: true })
```

### 真实数据形状（实测采样）

```
part.data.type   tool 733 · step-start 689 · step-finish 664 · text 484 · reasoning 469 · timeline 17
message.role     assistant 706 · user 120
semantics        real_user/user_prompt/visible
                 agent_runtime/assistant_response/visible
                 agent_runtime/{system_reminder,todo_reminder,background_notification}/hidden
                 system/timeline_event/visible
```

```js
text        {"type":"text","text":"…","time":{"start":…,"end":…}}
reasoning   {"type":"reasoning","text":"…","metadata":{…},"time":{…}}
step-start  {"type":"step-start"}
step-finish {"type":"step-finish","reason":"stop","cost":0,"tokens":{"total":…,"input":…,"output":…,"reasoning":…,"cache":{"read":…,"write":…}}}
tool        {"type":"tool","callID":"call_…","declarationIndex":0,"tool":"Bash","metadata":{},
             "state":{"status":"completed","input":{"command":…,"description":…},
                      "output":"…","title":"Bash","metadata":{…},"time":{"start":…,"end":…}}}
```

`message.data` 关键字段：`role / time{created,completed} / parentID / modelId / providerId / mode / planEnabled / agent / path{cwd,root} / cost / tokens / finish / semantics / anchor{turnId,historyRoundCount,orderedMessageIds}`。

### project_id 派生规则

```
project_id = "proj_" + lowercase(cwd).replace(/[\\/:]+/g, "-")   // 截断 85 字符
真实值来自 ~/.zcode/workspace/draft-<uuid>，不是会话 cwd
```

### 已知限制（重要）

写进 `session/message/part` 后在库里能读回、`pragma integrity_check` 也 ok，但 **ZCode 侧栏不会显示**——真实会话还配了 `session_input`（sendTopic×N）和 `session_entry`（runtime/execution_state、runtime/model_selection、runtime/workspace_checkpoint），而且 `directory` 必须在 `~/.zcode/workspace/draft-*` 下。

**结论：要迁进 ZCode，走"借壳"**——让用户在 ZCode 里新建一个任务，然后保留它的 `session` 行与附属行，只替换 message/part。这和 Kimi 那边是同一个套路。

---

## 三、Kimi Code 会话存储（迁移用，已真机打通）

```
~/.kimi-code/sessions/<workspaceKey>/<sessionId>/agents/main/wire.jsonl
workspaceKey = "wd_" + slug + "_" + sha256(路径, 正斜杠)[:12]
```

- 首行 `{"type":"metadata","protocol_version":"1.5",…}`
- 用户消息 → `context.append_message`（`message.toolCalls` **必须存在**，空数组也行）
- 助手内容/工具 → `context.append_loop_event`：

```
step.begin → content.part(think/text) → tool.call → tool.result → step.end
tool.call   {toolCallId, name, args, display:{kind:"command",command,cwd,language}}
tool.result {parentUuid:<tool.call 的 uuid>, toolCallId, result:{output,durationMs}}
```

- 环境声明行（metadata / runtime.set_binding / profile.bind / llm.tools_snapshot …）**照抄**，只改 time/workspaceId/cwd
- 派生文件（`.index-cache` / `.index-dirty` / `server/events`）**不要写**
- 侧栏列表来自**服务端登记**，不是扫目录 → 同样走"借壳"

**两个真机报错教出来的规矩**：
- 把工具塞进 `message.toolCalls` → `ZodError: items[].steps[].frames[].name`
- 删掉 `toolCalls` 字段 → `e.toolCalls is not iterable`（加载器会遍历它）

---

## 四、写别人数据的安全动作（每次都做）

1. **备份**：整库 `copyFile` 到 `.bak-<时间戳>`；Kimi 是单文件则备份 `wire.jsonl`。
2. **进程守卫**：写 SQLite 前确认目标应用已退出；副本可显式 `allowWhileRunning` 放开。
3. **单事务**：`BEGIN IMMEDIATE` … `COMMIT`，失败 `ROLLBACK`。
4. **回读校验**：写完立刻按 id 读回 message/part 数量 + `pragma integrity_check`。
5. **原子落位**（文件型目标）：先写 `<target>.staging-<ts>`，再 `rename` 到正式位置——应用在跑也只会读到完整文件。

## 五、权限坑（这台机器上反复踩到）

DSH 的 shell 令牌是**受限完整性**：能读 `C:\Users\<user>\.kimi-code` / `.zcode`，**不能写**（`EPERM` / `Access denied`）。但 **DSH 的文件工具（write/edit）能写**，因为它走宿主进程。

所以：
- 需要用户自己跑命令时，给一条 `.ps1`/`.cmd`（**纯 ASCII**，Windows PowerShell 5.1 会把无 BOM 的 UTF-8 当 ANSI 读，中文会导致"字符串缺少终止符"）
- 写 JSON 时用 `[IO.File]::WriteAllText(..., UTF8Encoding($false))`，别用 `Set-Content -Encoding UTF8`（会加 BOM，目标应用可能解析失败）
- `fs.cpSync` / `fs.rmSync` 在中文长路径上会 EIO / 静默不删 → 手写递归

## 六、可复用脚本（`scripts/`）

三份脚本都是这次实战里跑通的，放在本 skill 的 `scripts/` 下，**只读导出、不写目标应用的库**：

| 脚本 | 干什么 | 前提 |
|---|---|---|
| `scripts/trae_cdp_export.py` | TRAE / 同类 Electron 聊天工具：CDP 挂 9222，点开每个任务，滚动抓消息 → `trae_work_export/*.md` | 应用以 `--remote-debugging-port=9222` 启动；本机有 `aiohttp` |
| `scripts/bridge_export.py` | ZCode（sqlite 副本）+ Kimi（wire.jsonl）→ `code_tool_export/*.md` | 读 `~/.zcode` / `~/.kimi-code`，输出写在工作目录 |
| `scripts/scrub_exports.py` | 对上面两份产出脱敏 → `sanitized/` | 传导出根目录；`--dry-run` 只看不改 |

```bash
# 1. 导出（TRAE 要先带调试端口启动；ZCode/Kimi 不用启动）
python scripts/trae_cdp_export.py
python scripts/bridge_export.py

# 2. 脱敏（先 dry-run 看命中多少）
python scripts/scrub_exports.py code_tool_export --dry-run
python scripts/scrub_exports.py code_tool_export
python scripts/scrub_exports.py trae_work_export

# 3. 核对（必须无残留再入库）
grep -rlE 'Administrator|sk-[a-z0-9]{20,}' <导出根>/sanitized/
```

脚本里的输出目录都相对脚本所在位置，没有个人路径硬编码；换机器只要数据目录在 `~/.zcode` / `~/.kimi-code` 就能直接用。

## 七、加密会话库读不了时：CDP 挂渲染进程（TRAE 实测）

TRAE SOLO CN（窗口标题 `TraeWork CN`）的 `ModularData/ai-agent/database.db` 是**整库加密**，不是 SQLite，也不是「md5(应用名)+前16字节IV」那套：

```
头 16 字节 08 a2 d9 1d ...；搜 'SQLite format 3' / 'CREATE TABLE' 都是 -1
```

试 16 个候选密钥名 × 两种哈希全失败。正确解法：

```powershell
# 干净重启并开调试端口（先杀干净所有进程，否则参数不生效）
Get-Process | ? ProcessName -eq 'TRAE SOLO CN' | % { $_.Kill() }
Start-Process 'D:\TRAE SOLO CN\TRAE SOLO CN.exe' -ArgumentList '--remote-debugging-port=9222'
# 判活：GET http://127.0.0.1:9222/json/list，取 type=page 的 webSocketDebuggerUrl
```

**别 `Page.reload`**：会把工作台的 IPC 连接弄坏，消息全空。要恢复只能干净重启。

CDP 连上后，Python 侧 `aiohttp` 就够（本机没 `websocket-client`，但 `aiohttp` 有）：

```python
await ws.send_json({"id": 1, "method": "Runtime.evaluate", "params": {
    "expression": js, "awaitPromise": True, "returnByValue": True}})
```

消息节点结构（TRAE/同类 Electron 聊天工具通用套路）：

```
[data-role][data-message-id]     role=user|assistant，id 去重，data-message-index 排序
[data-role="user"] 里 innerText 常为空（虚拟列表未绘制）→ 回退 textContent
virtualized-message-list-view__scroller  按 scrollTop 比例滚 0/.2/.4/.6/.8/1 收集
```

**三个实测坑**：

1. `Runtime.evaluate` 返回的 `value` 可能是 Map / 不可序列化对象 → 先 `Object.keys` / `size` 探形状，别直接 `.slice()`
2. `Input.dispatchMouseEvent` 点任务列表**常常不生效**；`element.scrollIntoView(); element.click()` 的 JS 原生点击才可靠
3. 切任务必须**校验已完成**（标题栏 `[class*="taskName"]` 文本 == 目标，或首条用户消息变了），否则抓到的是上一个任务的内容。只等固定秒数会把 3/4 的文件写成同一段对话

滚动后若 4 轮采集数量不再增长就停；第一次导出 110 条里 18 条空正文，加 `textContent` 回退后变 154 条、0 空块。

---

## 八、导出对话时的 SQLite 坑（ZCode 实测，四个都踩了）

1. **只读模式打不开**：`sqlite3.connect('file:...?mode=ro', uri=True)` 报 `unable to open database file`，但库本身 `pragma integrity_check = ok`、前 16 字节正是 `SQLite format 3`。原因是 DSH shell 受限完整性，SQLite 要在 `~/.zcode` 目录建临时文件被拒。**解法：`shutil.copy2` 到工作目录再打开**（187 MB，秒级）。
2. **游标复用**：外层 `for row in cur.execute(...)` 迭代时，内层又用同一个 `cur.execute(...)`，外层迭代器失效，报的错还是 `unable to open database file`（误导性极强）。**解法：外层 `.fetchall()` 或用独立 cursor**。
3. **role 不在列里**：`message` 表只有 `id/session_id/time_created/time_updated/data/sequence`；`role` 在 `data` 的 JSON 里。直接 `m.get('role')` 会全部跳过，导出 0 条。
4. **同一 sid 多份文件**（Kimi）：`agents/main/wire.jsonl` 有备份/多 agent 副本，按 session id 命名会覆盖（11 份只剩 8 份）。**解法：用完整相对路径做唯一后缀 + 撞名加 `-2/-3`**。

Kimi wire.jsonl 解析：`context.append_message`（`message.toolCalls` 必须存在，空数组也行）→ 用户/助手正文；`context.append_loop_event` 的 `content.part`（think/text）、`tool.call`、`tool.result` → 工具链。派生文件（`.index-cache`/`.index-dirty`/`server/events`）不要写。

---

## 九、卸载并迁移三件套（TRAE / ZCode / Kimi）

顺序固定：**导出 → 脱敏 → 卸载 → 清残留 → 全盘复查**。

1. 先确认导出文件落盘并计数，再动卸载器。
2. 正规卸载器静默跑：`Uninstall ZCode.exe /VERYSILENT /SUPPRESSMSGBOXES`，退出码 0 才算成功。
3. 卸载器**不清** `%APPDATA%/<应用名>` 和 `~/.<应用名>`，必须手动 `Remove-Item -Recurse -Force`。
4. 还有一类残留：**更新器缓存**（`@zcodedesktop-updater` / `kimi-code-app-updater`），各 180–230 MB，卸载器也不会删。
5. 复查三处：顶层目录、`Get-Process`、注册表 `HKCU/HKLM .../Uninstall` 的 DisplayName。

**脱敏**（导出含个人信息，入库前必做）：

- `C:\Users\<account>\...` 与 `C:/Users/<account>/...` 与 `/c/Users/<account>/...` 三种写法都要覆盖
- JSON 转义后的 `C:UsersAdministrator`（反斜杠丢失）单一条兜底规则
- 文件名本身也要扫（标题里带账户名/人名时文件名同样泄漏）
- 手机号/邮箱/密钥/身份证按规则替换；**公共机构名（高校、公司、仓库名）保留**，否则内容不可读

**跨工具去重**：标题归一化后只算候选，必须拉首条用户消息**核对内容**再判。标题子串会误伤——例：Kimi「个人主页骑行子页面」与 DSH「个人主页」/「高德骑行路线」都沾边，其实是不同任务。合并的在索引里留 `duplicate_of` 引用，不另计工作量。

---

## 十、复用清单

| 想干什么 | 去哪看 |
|---|---|
| 给 ZCode 加模型 | `resources/config/provider/zcode-builtin.json`（模板）→ `~/.zcode/v2/provider_config.json`（规则） |
| 读 ZCode 对话 | `~/.zcode/cli/db/db.sqlite` 的 session/message/part |
| 读 Kimi 对话 | `~/.kimi-code/sessions/**/wire.jsonl` |
| 找 Electron 应用的 schema | asar：`readUInt32LE(4)` / `(12)` / JSON at 16 / data at `8+headerSize` |
| 判断能不能写 | 先 `New-Item` 探针；不行就交宿主文件工具或用户脚本 |
| 加密会话库读不了 | 走 CDP 从 DOM 抓（见第七节） |
| 卸载并迁移 | 导出 → 脱敏 → 正规卸载器 → 手动清残留（见第九节） |

对应 DSH 插件（本机已有）：`@zhuobichen/dsh-kimi-bridge`（Kimi 双向，含 `includeTools`）、`@zhuobichen/dsh-zcode-bridge`（ZCode 双向，写库默认 dry-run）。

---
