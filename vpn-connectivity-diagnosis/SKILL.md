---
name: vpn-connectivity-diagnosis
description: >
  VPN 连不上、翻墙客户端显示「未受保护 / 连接失败 / 无网络连接」时的分层排障：在**不破坏当前网络环境**的前提下，先只读取证（系统代理、TUN 适配器、路由、DNS、时间、客户端日志），再用 ICMP/TCP/UDP 分层探测定位阻断点，最后给出最小改动修复。覆盖 Wireguard（UDP 握手超时）、Shadow/Dtls/OpenVPN/IKEv2 协议切换、自动选择模式覆盖配置、Windows 完整性级别挡住 GUI 自动化等真实陷阱。当用户说「VPN 连不上」「ZoogVPN/Clash/某 VPN 客户端连不上」「Wireguard handshake 失败」「换了节点还是不行」「帮我查网络问题但要谨慎」时使用。
---

# VPN 连通性分层排障（不破坏现有网络）

回答一类问题：**某个 VPN 客户端连不上，怎么在不搞坏现有网络的前提下查清并修好。**

这套方法来自一次真实排障（ZoogVPN 在大陆网络下 Wireguard 连不上），核心不是记住某个客户端的按钮，而是**先分层定位断点、再做最小改动**。

## 第一原则（不可违背）

1. **先只读，后动手。** 全程默认只读诊断；任何写操作（改配置、开代理、动适配器）都要先向用户说明影响并取得同意。
2. **不破坏当前网络环境。** 不要 `netsh reset`、不要重置 Winsock、不要动默认路由/DNS 全局设置、不要卸载适配器。这些"重置大法"会连带搞坏正常上网。
3. **优先用客户端自己的日志。** 客户端日志直接告诉你失败在哪一层（握手？认证？DNS？），比从外部猜快一个数量级。
4. **区分"服务器不通"和"协议被挡"。** 换节点无效时，问题往往在协议/端口，不在节点。

## 排障流程

### 第 0 步：确认诉求与环境

- 是否强调「之前能连」——这是关键线索，说明是**环境变化**而非配置一直错。
- 记录最近的系统变更时间点：Windows 更新、新装 VPN/代理软件、驱动变动。**嫌疑窗口通常就在这里。**

### 第 1 步：只读取证（Windows）

```powershell
# 适配器与 IP
Get-NetAdapter | Select Name,InterfaceDescription,Status,ifIndex
Get-NetIPAddress -AddressFamily IPv4 | Select InterfaceAlias,IPAddress
Get-NetRoute -DestinationPrefix '0.0.0.0/0'        # 默认路由是否唯一、有无残留 VPN 路由

# DNS / hosts
Get-DnsClientServerAddress -AddressFamily IPv4
Get-Content "$env:SystemRoot\System32\drivers\etc\hosts" | Where-Object {$_ -and -not $_.StartsWith('#')}

# 时间（Wireguard 对时间敏感）
Get-Date; w32tm /query /status

# 代理（注意 ProxyEnable 与 ProxyServer 可能不一致）
Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' |
  Select ProxyEnable,ProxyServer,ProxyOverride,AutoConfigURL
netsh winhttp show proxy

# 相关进程与服务
Get-Process | Where-Object {$_.ProcessName -match 'vpn|clash|wireguard|tun2socks|mihomo'}
Get-Service | Where-Object {$_.Name -match 'wireguard|vpn|ike|rasman'}
```

判定要点：
- 默认路由应只有一条且指向家用网关；残留 VPN 路由会劫持流量。
- `ProxyEnable=0` 但 `ProxyServer=127.0.0.1:7897` 是常见残留，无害但会误导；确认端口是否真的在听（`Get-NetTCPConnection -State Listen`）。
- 时间差 > 几分钟会让 Wireguard 握手失败——用 `Invoke-WebRequest` 取 HTTP Date 头对比。

### 第 2 步：读客户端日志（最高价值）

先找日志，别猜。常见位置：

- 客户端安装目录下 `log/`、`logs/`、`Resources/*/log*.txt`
- `%APPDATA%` / `%LOCALAPPDATA%` / `ProgramData` 下的产品目录
- 事件查看器 `Get-WinEvent -FilterHashtable @{LogName='System';...}`

在日志里搜这些关键词：

```powershell
Select-String -Path <日志> -Pattern 'handshake|timeout|did not complete|Error|Success: True|protocol|ServerChange'
```

**必看两件事：**
1. 最新的失败发生在哪一层（TUN 创建？握手？认证？）
2. 历史成功记录用的什么协议、什么节点——`Success: True` 的行是金矿。

> 真实案例：日志显示 `Handshake for peer 1 did not complete after 5 seconds`，直接锁定 UDP 握手；同时翻到两个月前 `Success: True ... ActualProtocol: Wireguard`，证明协议曾经可用 → 是环境变化。

### 第 3 步：分层探测握手指出的端点

从日志里拿到握手 IP:Port（如 `170.130.200.154:8080`），做三层探测：

```powershell
$ip='1.2.3.4'; $port=8080
# L3: ICMP
Test-Connection -ComputerName $ip -Count 3
# L4 TCP
Test-NetConnection -ComputerName $ip -Port $port
# L4 UDP（Wireguard 用 UDP，必须单独测）
$u=New-Object System.Net.Sockets.UdpClient; $u.Client.ReceiveTimeout=3000
$b=[Text.Encoding]::ASCII.GetBytes('probe'); [void]$u.Send($b,$b.Length,$ip,$port)
try { $ep=New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Any,0); $u.Receive([ref]$ep) } catch { $_.Exception.SocketErrorCode }; $u.Close()
```

诊断矩阵：

| ICMP | TCP | UDP | 判断 |
|------|-----|-----|------|
| ❌ | ❌ | ❌ | 节点 IP 不可达 / 被封 —— 换节点有意义 |
| ✅ | ❌ | ❌ | **节点在线但特定端口被挡** —— 换节点无效，是协议/端口级阻断 |
| ✅ | ✅ | ❌ | UDP 单独被挡（典型 GFW/运营商 UDP 过滤） |

**这是全流程最关键的分叉：ICMP 通但 UDP 不通时，不要浪费时间换节点，直接换协议。**

### 第 4 步：按结论做最小改动

按侵入度从低到高，逐项确认后再做：

1. **换协议**（最优先，零系统改动）：在客户端内把 Wireguard 换成 Shadow / Dtls / OpenVPN / IKEv2。历史成功记录用过哪个就先试哪个。
2. **换节点**：仅在"ICMP 也不通"时才值得；否则多节点同端口会同样失败。
3. **改客户端配置**：注意**自动选择 / 最快地点**模式会在每次连接时重写 `selected_server_id`，手改配置文件会被覆盖——先确认用户是手动选节点还是自动选择。
4. **恢复代理出口**（会动全局开关，必须用户明确同意）：启动代理客户端并开系统代理/TUN，让 VPN 流量走代理出去。
5. **绝不**：网络重置、Winsock 重置、全局 DNS 改动、卸载适配器。

### 第 5 步：验证

- 重连后看日志的握手目标 IP 是否变化、是否出现 `Success: True` / `Connected`。
- 用户侧确认界面从「未受保护」变为已连接。
- 把最终根因和处理顺序写回记忆/文档，避免重复踩坑。

## 常见陷阱（血泪经验）

- **自动选择覆盖手改配置**：`user.config` 里 `selected_server_id` 手改后，自动选择模式一连就重写。先问用户是手动还是自动。
- **多个节点全用同一 UDP 端口**：Wireguard 常统一走 UDP 8080。换节点≠换端口，ICMP 通 UDP 不通时换节点必然白忙。
- **僵尸进程**：`Get-Process` 能看到、`Responding=True`，但 `CPU=0 / WS=0MB / Threads=0 / MainWindowHandle=0` —— 这是没线程没窗口的空壳，任务管理器搜不到，也不再写配置，不影响新实例。别浪费时间杀它。
- **Windows 完整性级别挡住 GUI 自动化**：DSH/pwsh 通常是 Medium（`S-1-16-8192`），而管理员运行的 VPN 客户端是 High（`S-1-16-12288`）。`SetWindowPos`、`Stop-Process`、注册计划任务、WMI `Terminate` 都会 `Access denied`；UAC 静默策略在非交互式会话里也可能不真正提权。此时不要再死磕自动化，改为**给用户明确操作指引**或走配置层。
- **WFP 过滤器枚举需要管理员**：`netsh wfp show filters` 报 error 5 是正常的，不必当线索。
- **`ProxyEnable=0` 但有残留 `ProxyServer`**：无害，别当成"代理还在生效"。

## 现成工具（先查再做）

动手前先看有没有现成诊断工具，避免重复造轮子：

- `Edge-Echo/dsh-netassist`（DSH 专用）：`doctor` 一条命令查系统代理/端口/TUN/GitHub 连通性/hosts 冲突；`diag <host>` 查 DNS→TCP→HTTP 全链路。
- `firezone/probe`：Wireguard 连通性探针（官方服务已关停，需自托管）。
- `wg-doctor`（Codeberg, hniehus）：只读分析 `wg show` 输出。
- 安装第三方 DSH 插件时注意版本校验：`engines.dsh` / peer dependency 不匹配会被拒。版本豁免意味着崩溃/数据丢失风险，必须向用户明确说明并取得**明确授权**后才开。

## Related Skills

- `$diagnose` — 通用 bug 诊断纪律（复现→假设→插桩→修）
- `$dsh-doc` — 安装/调试 DSH 插件与版本豁免的权威说明
- `$windows_activity_forensics` — 本机活动痕迹取证（同属网络安全类）
