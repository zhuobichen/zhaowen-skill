# zhaowen-dsh

赵文自己的 **DeepSeek Harness（DSH）** 插件与工具集：**27 个包**，覆盖会话管理、沙箱与权限、生图生视频、跨工具会话迁移、远程执行、若干 MCP 桥接，以及一个 TUI 前端和一个独立终端客户端。

> ⚠️ **开发门禁（必读）**：[`docs/门禁-等待与取消.md`](docs/门禁-等待与取消.md)
>
> 任何**可能长时间不返回**的工具，都必须满足两条铁律：
> **① 每一个 await 都有「无论如何都会结束」的兜底；② 每个工具都接 `exec.signal`。**
> 两次真实事故（`host_exec` 挂死 QQ 会话、`generate_video` 生成成功却永不返回）都出在这两条上。
> 提交前跑：`node scripts/check-await-safety.mjs`（退出码 1 = 有 [必错]）。
>
> 另有一条**改名门禁**：`node scripts/check-plugins.mjs`（CI 里也跑）会核对每个包的
> `cordis.patch.yml` 引用的模块名 —— 改名只改 `package.json`、漏改 patch，重启后插件会
> `enabled:true` 但 `fiberPhase:null`（工具消失、面板 404，启动日志里很不显眼）。

| 目录 | 包名 | 是什么 |
|---|---|---|
| [`packages/dsh-balance`](packages/dsh-balance) | `@zhuobichen/dsh-balance` | **DSH 插件**：DeepSeek 账户余额作为输入框上方的一行（宿主半身：只读路由 + `/bal` 命令 + TUI `\${balance}` 槽位；**客户端半身也在本包内** `client/client.js`）。移植自 Claude Code 的 `deepseek-balance` mod |
| [`packages/dsh-moon-band`](packages/dsh-moon-band) | `@zhuobichen/dsh-moon-band` | **DSH 插件**：输入框上方一行月光——月相 + 月龄 + 一句古诗（宿主半身：读 46167 句语料、算月相、`GET /dsh-moon-band/line`、`/moon` 开关；**客户端半身也在本包内**）。移植自 Claude Code 的 `moon-band` mod |
| [`packages/dsh-novel-pane`](packages/dsh-novel-pane) | `@zhuobichen/dsh-novel-pane` | **DSH 插件**：在会话里开一间可折叠的读书窗格（宿主半身：读文件、分页、记位置、`GET /dsh-novel-pane/state`、`/novel` 命令；**客户端半身也在本包内**）。移植自 Claude Code 的 `novel-pane` mod |
| [`packages/dsh-image-gen`](packages/dsh-image-gen) | `@zhuobichen/dsh-image-gen` | **DSH 插件**：agent 生图工具（`generate_image` / `edit_image` / `image_gen_status`，经 CDP 驱动本机豆包桌面版；**客户端半身也在本包内**，把工具卡片画成内联图片） |
| [`packages/dsh-deliverables-index`](packages/dsh-deliverables-index) | `@zhuobichen/dsh-deliverables-index` | **DSH 插件**：文档总览（宿主半身：`GET /dsh-deliverables/list`、`POST /dsh-deliverables/open`；**客户端半身也在本包内**，悬浮面板） |
| [`packages/dsh-team`](packages/dsh-team) | `@zhuobichen/dsh-team` | **DSH 插件**：多 Agent 团队编排（顺序接力 loop + DAG 图编排），角色化 agent 协作 |
| [`packages/dsh-cc-tui`](packages/dsh-cc-tui) | `dsh-cc-tui` | **DSH 插件**：Claude Code 风格的交互式 TUI 入口（基于移植的 Ink core） |
| [`packages/dsh-term`](packages/dsh-term) | `dsh-term` | **独立的终端客户端**（不是插件）：像 Claude Code 一样住在终端的 DSH 前端 |
| [`packages/dsh-import`](packages/dsh-import) | `@zhuobichen/dsh-import` | **DSH 插件**：把 Claude Code / Codex 的本地会话导入 DSH（扫描 + 导入 + 用 DSH 自己的还原器校验） |
| [`packages/dsh-remote-exec`](packages/dsh-remote-exec) | `@zhuobichen/dsh-remote-exec` | **DSH 插件**：把任务推到常开的腾讯云服务器上跑——远端执行、后台作业、双向传文件 |
| [`packages/dsh-agent-supervisor`](packages/dsh-agent-supervisor) | `@zhuobichen/dsh-agent-supervisor` | **DSH 插件**：主管 Agent，管理其它会话（派活 / 查状态 / 改名 / 记记忆），设计上没有删除能力 |
| [`packages/dsh-agent-dispatch`](packages/dsh-agent-dispatch) | `@zhuobichen/dsh-agent-dispatch` | **DSH 插件**（纯 ESM 无构建）：判断一件事该单 Agent 做还是派子 Agent，带成本量级与渐进式披露路线 |
| [`packages/dsh-plugin-gate`](packages/dsh-plugin-gate) | `@zhuobichen/dsh-plugin-gate` | **DSH 插件**：会话级插件闸门——默认全量注入，开闸后只注入指定插件的能力 |
| [`packages/dsh-sandbox-grant`](packages/dsh-sandbox-grant) | `@zhuobichen/dsh-sandbox-grant` | **DSH 插件**：为指定会话切换沙箱模式（提权/降权），带审计与升级守卫；附 `host_exec`（绕过沙箱子进程隔离，按会话授权） |
| [`packages/dsh-capability-audit`](packages/dsh-capability-audit) | `@zhuobichen/dsh-capability-audit` | **DSH 插件**（纯 ESM 无构建）：能力体检——skill 触发率、MCP 健康度、工具成功率，附建议 |
| [`packages/dsh-kimi-bridge`](packages/dsh-kimi-bridge) | `@zhuobichen/dsh-kimi-bridge` | **DSH 插件**（纯 ESM 无构建）：DSH ↔ Kimi Code 会话迁移（列会话 / 导出 / 导入） |
| [`packages/dsh-zcode-bridge`](packages/dsh-zcode-bridge) | `@zhuobichen/dsh-zcode-bridge` | **DSH 插件**：DSH ↔ ZCode 双向会话迁移；写库默认 dry-run、写前备份、单事务、ZCode 在跑就拒绝 |
| [`packages/dsh-web-search-yuanbao`](packages/dsh-web-search-yuanbao) | `@zhuobichen/dsh-web-search-yuanbao` | **DSH 插件**：腾讯元宝搜索作为 `ctx.web` 的搜索提供方，可回落到 DeepSeek 搜索 |
| [`packages/dsh-theme-kaguya-hime`](packages/dsh-theme-kaguya-hime) | `@zhuobichen/dsh-theme-kaguya-hime` | **DSH 主题**：超时空辉夜姬皮肤——蜡笔绘本背景、Q 版八千代头像、`TSUKUYOMI STAGE` 字标、冷蓝白配色（只换颜色 token，不动布局） |
| [`packages/dsh-client-ui-voice`](packages/dsh-client-ui-voice) | `@zhuobichen/dsh-client-ui-voice` | **DSH 插件**（只有客户端半身）：输入框工具行的麦克风按钮——语音转草稿，从不自动发送 |
| [`packages/dsh-craft-anything`](packages/dsh-craft-anything) | `@zhuobichen/dsh-craft-anything` | **DSH 插件**（配置型）：通过 MCP 接入 [Craft Anything](https://github.com/storytold/craft-anything) 的净室逆向引擎——315 个检查工具、Study→Build→Check→Ready 复刻流水线 |
| [`packages/dsh-tencent-mcp`](packages/dsh-tencent-mcp) | `@zhuobichen/dsh-tencent-mcp` | **DSH 插件**（配置型）：腾讯 MCP 全家桶——腾讯文档（HTTP）、QQ 邮箱 IMAP、CVM、TAT、COS、IMA；凭据走 `.env`，按行启停 |
| [`packages/dsh-zotero-mcp`](packages/dsh-zotero-mcp) | `@zhuobichen/dsh-zotero-mcp` | **DSH 插件**（配置型）：接 Zotero 插件 `zotero-mcp-plugin` 的本地 MCP 服务，工具注册为 `mcp__zotero__*` |
| [`packages/dsh-weflow-mcp`](packages/dsh-weflow-mcp) | `@zhuobichen/dsh-weflow-mcp` | **DSH 插件**（配置型）：接 WeFlow CLI 自带的 MCP——本机微信聊天、收藏、公众号日报、知识库、朋友圈、微信读书 |
| [`packages/dsh-rea-video`](packages/dsh-rea-video) | `@zhuobichen/dsh-rea-video` | **DSH 插件**：接 rea-video CLI——逐镜头判断视频是实拍/AI/3D/代码做的，产出带证据的 report.html 与复刻方案 |
| [`packages/dsh-design-workbench`](packages/dsh-design-workbench) | `@zhuobichen/dsh-design-workbench` | **DSH 插件**（宿主 + 客户端两半）：前端设计工作台——把本机已有的八种真实设计样式做成可横向对比的卡片（同一块迷你界面换皮），点一下复制「引用给 AI」的整段 token，或「选中它」落盘让 AI 用 `design_style` 直接读到 |
| [`packages/dsh-mowan-console`](packages/dsh-mowan-console) | `@zhuobichen/dsh-mowan-console` | **DSH 插件**（宿主 + 客户端两半）：按**会话**软注入提示词 + 按**会话**切换模型，带「破甲工作台」Web 标签页实时显示哪个会话被改了什么；改动全部落 `changes.jsonl` 审计。不动宿主源码、不碰审批与沙箱 |
| [`packages/dsh-one`](packages/dsh-one) | `@zhuobichen/dsh-one` | **DSH 插件**（宿主 + 客户端两半）：**一号**——DSH 的唯一入口。收下你说的事，先查会话知识图谱（标题 / 关键词 / 目录 / 摘要）挑最合适的会话派出去，再由后台监管盯着干完；新开会话必须经审批（面板按钮或 `/one allow`，命令走宿主、不经模型）。一号模式下左侧栏整条收起，已有会话退化成面板里的一份列表 |
| [`packages/dsh-schedule-badges`](packages/dsh-schedule-badges) | `@zhuobichen/dsh-schedule-badges` | **DSH 插件**（宿主 + 客户端两半）：给「自动化任务」列表每行补 `工作区 · 会话` 徽章——投递目标与会话关联分开画（后者对应会话旁的 ⏰ 标记），不用点进去才知道任务投给谁；附 `/retarget` 管理路由，可把任务改成投给任意已有会话 |
| [`packages/dsh-session-finder`](packages/dsh-session-finder) | `@zhuobichen/dsh-session-finder` | **DSH 插件**（宿主 + 客户端两半）：会话检索器——自建 SQLite FTS5 索引（中文 **bigram + 首字** 分词，绕开 `unicode61` 把整串汉字当一个 token 的坑）+ **JEV 判意图**（话题/原句/工具/时间窗口）→ 查询计划；BM25 × 时间衰减 × 覆盖度，按会话分组给片段。AI 侧是两层渐进式披露：`session_find`（找）→ `session_read`（读上下文）；UI 有侧栏面板与对话标签 |

带界面的插件是**一个包两半**：宿主半身（`main` / `exports["."]`）算数，客户端半身（`exports["./client"]` +
`dsh.client.platform=web`）画界面。两半在同一个包里，**装一次就够**——DSH 会从同一个 manifest 里
同时找到宿主入口和浏览器 bundle。

`dsh-client-ui-voice` 是唯一的例外：它只有客户端半身（麦克风按钮只需在浏览器里录音，不需要宿主做事）。

本仓库只做“放在一起”，不引入 workspace 依赖提升（各包包管理器不一样：`dsh-cc-tui` 用 pnpm，其余用 npm）。

## 技能（skills/）

除了插件，这里还放**技能包**——一份 `SKILL.md`（给 agent 读的规则与判据）+ 可选的脚本 / 模板，
agent 在需要时按需加载，不占常驻上下文。它们平时住在 `$DSH_HOME/skills/`，
仓库里的是源码，本机用 junction 链回去（`mklink /J %DSH_HOME%\skills\<name> <repo>\skills\<name>`）：

| 目录 | 技能 | 是什么 |
|---|---|---|
| [`skills/ppt-deck`](skills/ppt-deck) | `ppt-deck` | 做能投屏的 PPT：8 个版式的几何引擎（**先量再画**，放不下直接进 `issues`）、`deck.json → pptx` + 渲染回读（页数/备注/图）、soffice 预览（自己带 profile 与 TMP，绕开本机 `~/.config` 不可写）、MiniMax 按页生图、组装代码静态审查 + 受限执行。四道验收门：`validate` / `render` / `preview` / `check` |
| [`skills/project-workbench`](skills/project-workbench) | `project-workbench` | 外包/交付项目的文件化工作台：资料接入 → 信息对齐 → 人工确认 → 全周期规划 → 阶段计划 / 执行 → 质量门禁 → 人工评审 → 经验沉淀 → 结题归档。21 个脚手架/校验脚本（纯标准库）+ 18 份流程规则 + 26 个输出模板。源自 `zhuobichen/Workbench`（MIT © 2026 hyy1987，LICENSE 随包保留） |

技能不经过 Loader：改文件即生效（下次被 `skill` 工具加载时读的就是新内容）。

## 安装

> ⚠️ **`lib/` 不在仓库里**（`.gitignore` 忽略，`src/` 才是源码）。
> 带 `src/` 的包必须先构建一次才能加载，否则 `main` 指向的文件不存在。
> 完整说明见 **[BUILD.md](BUILD.md)**，一键构建：
>
> ```powershell
> powershell -File scripts\build-all.ps1
> ```

```sh
# 插件装到本地 DSH profile（link 安装，改动即时生效）
dsh plugin --profile web add ./packages/dsh-team
dsh plugin --profile web add ./packages/dsh-cc-tui

# 或从 npm 装（发布后）
dsh plugin --profile web add @zhuobichen/dsh-team
dsh plugin --profile web add dsh-cc-tui

# 终端客户端
cd packages/dsh-term && npm install && npm run build && npm start
```

上面举例的这三个（`dsh-team` / `dsh-cc-tui` / `dsh-term`）有独立的构建与发版流水线，细节看包内 README。
**其余 23 个插件都是 link 安装、无需构建**（纯 ESM 的连 `lib/` 都没有）。

## 发版

`dsh-team` / `dsh-cc-tui` / `dsh-term` 这三个包共享一个标签命名空间，用**带包名前缀的标签**触发对应流水线（其余包不发 npm，直接 link 使用）：

```sh
git tag dsh-cc-tui-v0.4.3 && git push origin dsh-cc-tui-v0.4.3
git tag dsh-team-v0.2.1   && git push origin dsh-team-v0.2.1
```

| 流水线 | 触发 | 说明 |
|---|---|---|
| `cc-tui-ci.yml` | 改 `packages/dsh-cc-tui/**` | pnpm 构建 + 12 条回归脚本 |
| `cc-tui-publish.yml` | 推 `dsh-cc-tui-v*` 标签 | 校验标签=package.json 版本后发 npm，**需要 `NPM_TOKEN` secret** |
| `team-ci.yml` | 改 `packages/dsh-team/**` | npm 构建（`tsc` 出 `lib/`） |
| `term-ci.yml` | 改 `packages/dsh-term/**` | npm 安装 + `tsc --noEmit` |

## 排障：插件激活失败（实测三类）

启动日志里 `dsh: warning: N entries did not activate` 或页面顶部 `HARNESS / Failed to load plugins`，按下面三类对号入座。

### 1. `ERR_MODULE_NOT_FOUND: Cannot find package '@deepseek-ai/dsh-tools'`

**症状**：`paper-workbench`、`rea-video` 这类纯 ESM 插件的 `index.js` 顶部 `import { defineTool } from '@deepseek-ai/dsh-tools'`，但**包目录里没有 `node_modules/`**。本仓库大多数插件是 link 安装、不需要构建，但**声明了 npm dependencies 的包必须自己装一次**：

```sh
cd packages/dsh-paper-workbench && npm install     # rea-video 同理
```

装完重启。注意 `@deepseek-ai/dsh-tools` 虽在 DSH 全局安装目录里也有一份，但 `link:` 安装的包在自己的目录树里解析依赖，不会往上找到全局那份。

### 2. `ERR_MODULE_NOT_FOUND: Cannot find package '@local/...'` / client 报错 `loaded without registering`

**症状**：插件包叫 `@zhuobichen/dsh-xxx`，但 `cordis.patch.yml` 的 insert `name:` 或 `client.js` 的 `window.__ModuleLoader__.load({ id: ... })` 里还写着旧名 `@local/dsh-xxx`。两端必须和 `package.json` 的 `name` **完全一致**，client 半身否则会 `loaded without registering` 并连带跳过同批的其他 bundle。

```sh
grep -rn '@local/' packages/*/  # 应该没有输出（排除 node_modules）
```

### 3. 页面 `Failed to load plugins / <pkg>: failed`，但 bundle 能 200 加载

**症状**：client bundle 成功执行、factory 也注册了，但激活阶段失败；try/catch 包住 factory 也捕获不到（因为异常在 runner 的 activation 阶段）。

**根因**：client 半身的 `exports.inject = {}` 是空的，而 `apply(ctx)` 里用了 `ctx.slots` / `ctx.locale` / `ctx.timer` 等服务。DSH 的动态插件系统要求**显式声明**才能访问服务，未声明会在 activation 时抛 `service "xxx" is not declared by your plugin`。修法：

```js
exports.apply = apply
exports.inject = ['slots', 'locale']   // 按实际用到的服务列，参考 dsh-image-gen 的 ['slots']
```

另外：`package.json` 的 `dsh.client.inject` 只列**真正的独立插件入口**。像 `@deepseek-ai/dsh-client-store`、`@deepseek-ai/dsh-client-ui-primitives` 这类已内嵌进主 frontend bundle 的模块虽然能被 `require()`，但不是独立 bundle 条目，列进去会让 boot 的依赖图判定失败；`require` 它们不需要在 `dsh.client.inject` 里声明。

**调试提示**：DSH 的 bundle rev 是基于 **client artifact 文件元数据**（mtime/ctime/size）算的，不是内容哈希；改了 `client.js` 才会换 rev，只改 `package.json` 的某些字段 rev 不变。页面硬刷新 `Ctrl+Shift+R` 才会拉新 bundle。

## 事故复盘

- [会话打开卡死：plugin-gate 每次 sync 枚举工具 schema + 全量事件数组（2026-12-06）](docs/事故-会话打开卡死-2026-12-06.md)

## 历史

由三个仓库合并而来，各自完整提交历史保留（`git subtree`）：

- `zhuobichen/dsh-team` → `packages/dsh-team`
- `zhuobichen/dsh-tui` → `packages/dsh-cc-tui`
- `zhuobichen/dsh-term` → `packages/dsh-term`

## 许可证

**MIT**，见 [`LICENSE`](LICENSE)（Copyright (c) 2026 zhuobichen）。可以自由使用、修改、再分发，保留版权声明与许可文本即可。

`packages/` 下每个包的 `package.json` 都写了 `"license": "MIT"`；已发布到 npm 的（`@zhuobichen/dsh-team`、`dsh-cc-tui`、`dsh-term` 等）还各自带一份 `LICENSE`。

别人做的插件与素材不在本仓库 MIT 范围内，出处、版本与许可证记在 [`THIRD-PARTY.md`](THIRD-PARTY.md)。
