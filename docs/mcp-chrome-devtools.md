# 让所有 Agent 都能调用 Chrome DevTools MCP（浏览器能力）

本项目/本机通过 **CC Switch** 统一管理各 CLI（Claude Code、Codex 等）的 MCP。
本文档说明如何让 chrome-devtools MCP 对**任意 Agent、任意项目**可用，以及常用调用方式。

## 这项能力是什么

`chrome-devtools-mcp` 是一个 stdio 型 MCP server，把一个真实 Chrome 暴露给 Agent，可用于：

- 打开 URL、截图、读取渲染后的 DOM / 控制台日志 / 网络请求
- 点击、输入、滚动等交互
- 跑 Lighthouse/性能 trace、模拟视口与设备

典型用途：**前端改完后亲眼核对渲染与响应式**（否则 Agent 只能靠 build 通过来间接判断，无法验证像素级效果）。

## 架构：真相源是 CC Switch 的 SQLite

```
~/.cc-switch/cc-switch.db  ──(CC Switch 写出)──▶  ~/.claude.json      (Claude Code 读)
   mcp_servers 表                                  顶层 mcpServers
   ├ enabled_claude                            ──▶  ~/.codex/config.toml (Codex 读)
   ├ enabled_codex
   └ enabled_gemini ...
```

- `mcp_servers` 表每行一个 server，`server_config` 是 JSON，`enabled_<app>` 是各 CLI 的开关。
- 打开某个 `enabled_<app>` 后，**CC Switch 负责把配置写出到该 app 的真实配置文件**。
- MCP **仅在 CLI 会话启动时加载**，改完必须**重启对应 CLI 会话**才生效（当前会话不会热加载）。

当前 `chrome-devtools` 的配置（来自 db，Windows）：

```json
{
  "type": "stdio",
  "command": "cmd",
  "args": ["/c", "C:\\Users\\<user>\\AppData\\Roaming\\npm\\chrome-devtools-mcp.cmd", "--no-usage-statistics"],
  "env": {
    "SystemRoot": "C:\\Windows",
    "PROGRAMFILES": "C:\\Program Files",
    "CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS": "1",
    "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"
  }
}
```

## 如何给某个 Agent 启用（3 种方式，按推荐度）

### 方式 A —— 通过 CC Switch（推荐，统一管理）

1. 打开 CC Switch → MCP 管理 → 找到 `chrome-devtools`。
2. 勾选目标 CLI（Claude / Codex / Gemini …）的开关。
3. CC Switch 会写出到对应配置文件。
4. **重启该 CLI 会话**。

命令行等价操作（CC Switch 未提供一键写出时的兜底）：

```bash
# 1) 在 db 打开开关（示例：Claude）
sqlite3 ~/.cc-switch/cc-switch.db \
  "UPDATE mcp_servers SET enabled_claude=1 WHERE id='chrome-devtools';"

# 2) 让配置进入 ~/.claude.json 顶层 mcpServers
#    —— 在 CC Switch 里切换一次 provider / 触发写出，或直接按方式 B 手动注入
```

> 注意：CC Switch 运行时，db 的内存态可能覆盖手改。改 db 后最好在其 UI 里触发一次写出，或重启 CC Switch。

### 方式 B —— 直接写 CLI 配置（不依赖 CC Switch 写出）

Claude Code（写入 `~/.claude.json` 顶层 `mcpServers`，对所有项目生效）：

```bash
claude mcp add -s user chrome-devtools \
  -- cmd /c "C:\Users\<user>\AppData\Roaming\npm\chrome-devtools-mcp.cmd" --no-usage-statistics
```

或手动把上面那段 JSON 塞进 `~/.claude.json` 的 `mcpServers`（本仓库已用脚本方式注入过一次，配置内容取自 db 以保证一致）。改完**重启 Claude 会话**。

### 方式 C —— 项目级 `.mcp.json`（只对单个项目、可提交入仓）

在项目根建 `.mcp.json`：

```json
{
  "mcpServers": {
    "chrome-devtools": {
      "type": "stdio",
      "command": "cmd",
      "args": ["/c", "chrome-devtools-mcp.cmd", "--no-usage-statistics"]
    }
  }
}
```

适合想把「这个仓库需要浏览器能力」这件事随代码一起分发的场景。

## 前置依赖

- Node/npm 全局已安装 `chrome-devtools-mcp`（`~/AppData/Roaming/npm/chrome-devtools-mcp.cmd` 存在）。
  重装：`npm i -g chrome-devtools-mcp`
- 本机装有 Chrome（`C:\Program Files\Google\Chrome\Application\chrome.exe`）。

## 验证是否可用

```bash
# 命令本身能跑
cmd //c "C:\Users\<user>\AppData\Roaming\npm\chrome-devtools-mcp.cmd" --help

# Claude 会话内确认已加载（重启会话后）
/mcp          # 应列出 chrome-devtools 及其工具
```

## 常用调用（Agent 视角）

启用并重启会话后，Agent 会多出 chrome-devtools 系列工具。核对前端的标准动作：

1. 确保 dev server 在跑。通过 Workbench Manager 启动时，当前配置是前端
   `127.0.0.1:7584`、后端 `127.0.0.1:8000`；手动 `npm run dev` 不保证固定端口，
   以 Vite 输出为准。
2. 用工具 `navigate` 打开实际前端地址；Manager 默认入口为
   `http://127.0.0.1:7584/#/overview`。
3. `take_snapshot` / 截图 核对渲染；`resize` 到不同视口验证响应式（如 1280/1536/768）。
4. 需要时读 `list_console_messages` / `list_network_requests` 排查报错。
5. `click` / `fill` 走策略、实验、数据、任务和报告工作流；当前 React 产品不含人工
   下单表单。

> 无头 vs 有头：默认有头（会弹出 Chrome 窗口）。CI/后台可在 args 加 `--headless --isolated`。

## 排错

| 现象 | 处理 |
|---|---|
| `/mcp` 里没有 chrome-devtools | 没重启会话；或配置没写进 `~/.claude.json` |
| 启动超时 | 首次启动会下载/定位 Chrome，等一下；或加 `-e` 指定 Chrome 路径 |
| 命令找不到 | `npm i -g chrome-devtools-mcp`，确认 `~/AppData/Roaming/npm` 在 PATH |
| 端口占用/连不上 | 用 `--isolated` 起临时 profile，避免与日常 Chrome 冲突 |

## 变更记录

- 2026-07-07：在 cc-switch.db 打开 `chrome-devtools` 的 `enabled_claude`，并把配置注入 `~/.claude.json` 顶层 `mcpServers`（配置内容取自 db）。改动前均已备份（db → `~/.cc-switch/backups/`，claude.json → 同目录 `.bak-add-devtools-*`）。**需重启 Claude 会话后生效。**
