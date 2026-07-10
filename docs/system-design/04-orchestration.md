# 04 · 进程编排（Go / Orchestration）

> `cmd/` 下两个 Go 入口：**`workbench-manager`（Wails 桌面 GUI）** 与
> **`workbenchctl`（终端 TUI）**。二者共享 `internal/manager`，负责启停 backend、L1 collector、
> frontend 三个子进程。改端口/部署/进程行为看这里。

---

## 1. 两个管理器对比【现状】

| | `workbench-manager` | `workbenchctl` |
|---|---|---|
| 形态 | Wails 桌面应用（GUI，内嵌 Vue） | 纯终端 TUI（ANSI 清屏重绘） |
| 入口 | `cmd/workbench-manager/{main.go,app.go}` | `cmd/workbenchctl/main.go` |
| 配置 | **读 `config.toml`**（可编辑、持久化） | 读取同一 `config.toml` |
| 端口冲突 | 可选 kill（`kill_on_port_conflict` / Force）+ 保护 PID | 不主动 kill，仅显示 `external-port-open` |
| 环境注入 | 注入 `LIANG_*`（见 §4） | 通过共享 manager 注入同一组变量 |
| 日志 | 每服务环形缓冲（`max_lines`，默认 500），Wails 事件推 UI | 每服务环形缓冲 200 行，TUI 显示尾部 16 行 |
| 产物 | `bin/workbench-manager.exe`（+ `.lnk`） | `bin/workbenchctl.exe` |
| 适用 | 日常使用、给非开发者 | 快速开发、无 GUI 环境 |

> 两者的 `projectRoot()` 都靠**向上找同时含 `liang/` 和 `frontend/` 的目录**来定位仓库根
> （`app.go:775` / `main.go:324`）。所以从子目录运行也能找到根。

---

## 2. `workbench-manager`（Wails GUI）

### 2.1 启动与绑定【现状】
`main.go`：`//go:embed all:frontend/dist` 内嵌管理器自己的前端；`wails.Run` 绑定 `app`（`NewApp()`），
标题「Liang Workbench Manager」，窗口 1120×760。`OnStartup=app.startup`、`OnShutdown=app.shutdown`。
- `startup`：若 `workbench.auto_start=true` 则 `StartAll()`（`app.go:122`）。
- `shutdown`：`StopAll()`。

### 2.2 Wails 绑定的 App 方法（前端可调）【现状】
`app.go` 上导出的方法即 GUI API：
`GetConfig, GetConfigText, SaveConfigText, GetStatus,
StartAll, StopAll, RestartAll, ForceRestartAll,
StartService, ForceStartService, StopService, RestartService, ForceRestartService,
GetLogs`。
- `StartService(name)` 中 `name ∈ {"backend","collector","frontend"}`。
- `SaveConfigText`：校验 TOML → normalize → 写盘 → 重建服务 → 推状态（`app.go:150`）。
- `GetStatus` 回 `AppStatus{ProjectRoot,ConfigPath,BackendURL,FrontendURL,Services:[StatusSnapshot]}`。

### 2.3 `ManagedService` 生命周期【现状】
`start(env, forceKillPort)`（`app.go:359`）核心步骤：
1. 已在跑 → 直接返回。
2. 校验 `enabled/command/port`。
3. **端口占用处理**（`portOwner` 探测 + PID）：
   - `forceKillPort || kill_on_port_conflict` → 校验非保护 PID（`canTerminatePID`：PID>4 且非自身，`app.go:875`）→ `killProcessTree`（Windows `taskkill /T /F`）→ 等端口关闭。
   - 否则 → 视为**外部已存在服务**，记日志并成功返回（不重复起）。
4. 解析 workdir/command/args（支持 `{root}/{host}/{port}` 占位替换，`expand` `app.go:639`）。
5. `exec.Command`，Windows 下 `HideWindow + CREATE_NO_WINDOW`（`hideCommandWindow` `app.go:909`）。
6. 起进程 → 后台 `pipeLogs(stdout/stderr)` → `waitForReady`（轮询端口打开，超时 `start_timeout_seconds`）。

`stop()`（`app.go:477`）：Windows `taskkill /PID <pid> /T /F`，等端口关闭（`stop_timeout_seconds`）。

`snapshot()`（`app.go:498`）状态取值：`disabled` / `running` / `external-port-open` / `stopped`。

### 2.4 端口探测【现状】
- `portOwner`（`app.go:814`）：`net.DialTimeout` 判开；开则查 PID。
- PID 解析：优先 PowerShell `Get-NetTCPConnection`（`app.go:826`），失败回退 `netstat -ano`（`app.go:848`）。仅 Windows。

---

## 3. `config.toml` Schema【现状】

单一事实来源：`app.go` 的 `Config` 结构 + `defaultConfig()`（`app.go:676`）。当前值：

```toml
[workbench]
name = 'Liang Trading Workbench'
auto_start = false

[backend]
enabled = true
host = '127.0.0.1'
port = 8000
kill_on_port_conflict = false
start_timeout_seconds = 25
stop_timeout_seconds = 10
workdir = '.'
command = '.\.venv\Scripts\python.exe'
args = ['-m', 'uvicorn', 'liang.api:app', '--host', '{host}', '--port', '{port}']

[collector]
enabled = true
host = '127.0.0.1'
port = 8010
kill_on_port_conflict = false
start_timeout_seconds = 25
stop_timeout_seconds = 10
workdir = '.'
command = '.\.venv\Scripts\python.exe'
args = ['-m', 'liang.marketdata.l1.daemon', '--host', '{host}', '--port', '{port}', '--output-root', 'data/l1', '--symbols', 'BTCUSDT']

[frontend]
enabled = true
host = '127.0.0.1'
port = 7584                 # ⚠️ app.go 默认是 7586，见端口不一致说明
kill_on_port_conflict = false
start_timeout_seconds = 25
stop_timeout_seconds = 10
workdir = 'frontend'
command = 'npm.cmd'
args = ['run', 'dev']

[logs]
max_lines = 500
```

字段语义（`ServiceConfig` `app.go:52`）：
`enabled, host, port, kill_on_port_conflict, start_timeout_seconds, stop_timeout_seconds, workdir, command, args`。
- `args`/`command`/`workdir` 支持占位符 `{root} {host} {port}`。
- 缺省字段由 `normalizeConfig`（`app.go:710`）用默认值补齐；文件不存在时首次写出默认配置。

---

## 4. 环境注入（`LIANG_*`）【现状】

`envFor(name)`（`app.go:318`）在 `os.Environ()` 基础上追加，传给子进程：

| 变量 | 值 |
|---|---|
| `LIANG_BACKEND_URL` | `http://<backend.host>:<backend.port>` |
| `LIANG_BACKEND_HOST` | backend.host |
| `LIANG_BACKEND_PORT` | backend.port |
| `LIANG_COLLECTOR_URL` | `http://<collector.host>:<collector.port>` |
| `LIANG_COLLECTOR_HOST` | collector.host |
| `LIANG_COLLECTOR_PORT` | collector.port |
| `LIANG_FRONTEND_HOST` | frontend.host |
| `LIANG_FRONTEND_PORT` | frontend.port |

> 前端 `vite.config.js` 正是消费 `LIANG_FRONTEND_HOST/PORT` 与 `LIANG_BACKEND_URL`（代理目标）。
> 所以**通过管理器启动时，前后端端口自动对齐**；手动 `npm run dev` 则走 vite 默认（7586）。
> `workbenchctl` 与桌面管理器都通过 `internal/manager` 注入这些变量。

---

## 5. `workbenchctl`（终端 TUI）【现状】

`cmd/workbenchctl/main.go` 读取与桌面管理器相同的 `config.toml` 和共享服务状态。
- TUI 按键（`runTUI` `main.go:72`）：
  `s`=全启 `p`=全停 `r`=重启 `b`=切 backend `l`=切 collector `f`=切 frontend
  `1/2/3`=看日志 `c`=清日志 `q`=退出。
- `SIGINT/SIGTERM` → `stopAll` 后退出（`main.go:61`）。
- 无端口 kill 逻辑；端口被占仅显示 `external-port-open`（`main.go:234`）。

> **注意**：`workbenchctl` 用 **5173**，而管理器/config 用 7584/7586。三者都在后端 CORS 白名单里，
> 但如果你改了端口，记得对应更新（见 §7）。

---

## 6. 管理器自身的前端【现状】

`cmd/workbench-manager/frontend/`（**与主 `frontend/` 无关**，是管理器 GUI 的界面）：
- Vue 3 + Vite，组件在 `src/components/ui/*`（shadcn 风格 alert/badge/button/card/textarea）。
- `src/App.vue` 通过 Wails 绑定调用上面 §2.2 的 App 方法，显示服务状态、日志、编辑 config。
- 构建产物 `frontend/dist` 被 `main.go` 用 `//go:embed` 内嵌进 exe。

---

## 7. 构建【现状】

`build_workbench_manager.ps1`：
```powershell
# 1. 构建 L1 Parquet helper
go build -o "bin\l1-parquet.exe" ".\cmd\l1-parquet"
# 2. 构建管理器前端
cd cmd/workbench-manager/frontend && npm run build
# 3. Go 构建（desktop+production tag，隐藏控制台窗口）
go build -tags "desktop,production" -ldflags="-H windowsgui" -o "bin\workbench-manager.exe" ".\cmd\workbench-manager"
```
- `GOCACHE` 指到 `.tmp/go-build`。
- `go.mod`：module `liang`，go 1.22.0，`wails/v2 v2.12.0`、`pelletier/go-toml/v2`。
- `workbenchctl` 无专用脚本，直接 `go build -o bin\workbenchctl.exe ./cmd/workbenchctl`。

---

## 8. 改端口 checklist【约束 · 见 playbook】

改任一端口，**四处**必须一致，否则前端连不上后端或被 CORS 拦：
1. `config.toml`（`[backend].port` / `[frontend].port`）
2. `cmd/workbench-manager/app.go` 的 `defaultConfig` / `defaultConfigNoNormalize`
3. `cmd/workbenchctl/main.go` 常量 `backendPort` / `frontendPort`
4. `liang/api.py:75` CORS `allow_origins` 白名单

分步见 [06 · E](./06-playbooks.md#e-改端口)。

---

## 9. 编排改动验收【验收】
- 改 manager 后：`.\build_workbench_manager.ps1` 成功，`bin\workbench-manager.exe` 能启停三服务，状态/日志正常。
- 改 `workbenchctl`：`go build ./cmd/workbenchctl` 通过，TUI 按键行为符合预期。
- 改端口：管理器启动后前端能连后端，浏览器无 CORS 报错，`/api/health` 可达。
