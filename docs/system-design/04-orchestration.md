# 04 · 进程编排

最后核对：2026-07-12

`workbench-manager`（Wails GUI）和 `workbenchctl`（终端）共享
`internal/manager/` 的配置、服务生命周期和端口逻辑。产品 React 前端位于
`frontend/`；Wails 管理器自己的嵌入式前端是另一个应用。

## 1. 配置事实源

根目录 `config.toml` 是受管服务的事实源：

| Service | enabled | 默认地址 | 工作目录 | 命令 |
|---|---:|---|---|---|
| backend | true | `127.0.0.1:8000` | `.` | venv Python + uvicorn |
| collector | true | `127.0.0.1:8010` | `.` | venv Python + L1 daemon |
| frontend | true | `127.0.0.1:7584` | `frontend` | `npm.cmd run dev` |

不要在 `app.go`、CLI 或文档中维护另一套默认端口。若代码内置 fallback 必不可少，必须
由同一个 config default 生成，并用测试锁定一致性。

每个 service 支持 `enabled`、`host`、`port`、`kill_on_port_conflict`、
`disable_auto_restart`、启动/停止 timeout、`workdir`、`command` 和 `args`。
`{root}`、`{host}`、`{port}` 在启动时替换。

## 2. 生命周期

1. 解析根目录和配置。
2. 检查目标端口；默认不终止现有 owner，而把已监听端口视为外部服务。
3. 启动子进程并等待端口 ready。
4. 已成功 ready 的进程若意外退出，按 1/2/4 秒递增、最多 30 秒退避重启。
5. 连续失败达到上限后标记 crash loop，等待人工再次启动。
6. 停止时先请求子进程退出，超过 timeout 再按平台逻辑终止并确认端口释放。

自动重启只适用于至少成功 ready 一次的进程，避免错误命令无限循环。

## 3. Manager 行为

- 关闭 GUI 窗口会隐藏到系统托盘，不会停止服务。
- 托盘支持重新打开、启动/停止/重启全部服务和真正退出。
- 真正退出会先停止由 manager 启动的子进程。
- `workbenchctl.exe` 不创建 WebView，适合低内存的终端使用。
- 日志行数由 `[logs].max_lines` 限制；日志和凭证都不得提交。

Go 进程的内存限制只影响 manager 自身，不影响 Python、Node 或 WebView2 子进程。

## 4. 环境注入

Manager 按配置向子进程提供 host/port 等启动参数。Vite 读取
`LIANG_FRONTEND_HOST`、`LIANG_FRONTEND_PORT` 和 `LIANG_BACKEND_URL`；浏览器 API
默认使用相对 `/api`。交易 mode、venue 和凭证仍由环境变量控制，不应写入
`config.toml` 日志或 UI 明文。

## 5. 构建与验证

```powershell
.\build_workbench_manager.ps1
go test ./...
```

改编排时至少验证：默认 config 解析、端口冲突不误杀、ready timeout、停止释放端口、
异常退出退避、crash-loop 上限、GUI/TUI 共享行为和三个默认地址一致。
