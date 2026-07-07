package main

import (
	"github.com/energye/systray"
	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// startTray runs the system tray icon in its own goroutine. The tray lets the
// user reopen the hidden window, drive all services, and truly quit (closing
// the window only hides it — see HideWindowOnClose).
func (a *App) startTray() {
	go systray.Run(a.onTrayReady, func() {})
}

func (a *App) onTrayReady() {
	systray.SetIcon(trayIcon)
	systray.SetTitle("Liang Workbench")
	systray.SetTooltip("Liang Workbench Manager")

	mShow := systray.AddMenuItem("显示窗口", "显示管理器窗口")
	systray.AddSeparator()
	mStart := systray.AddMenuItem("启动全部", "启动 backend 和 frontend")
	mStop := systray.AddMenuItem("停止全部", "停止管理器启动的服务")
	mRestart := systray.AddMenuItem("重启全部", "重启全部服务")
	systray.AddSeparator()
	mQuit := systray.AddMenuItem("退出", "停止服务并退出管理器")

	// Left-clicking the tray icon reopens the window.
	systray.SetOnClick(func(systray.IMenu) { a.showWindow() })

	mShow.Click(a.showWindow)
	mStart.Click(func() { go a.mgr.StartAll() })
	mStop.Click(func() { go a.mgr.StopAll() })
	mRestart.Click(func() { go a.mgr.RestartAll() })
	mQuit.Click(a.quit)
}

func (a *App) showWindow() {
	if a.ctx == nil {
		return
	}
	wailsruntime.WindowShow(a.ctx)
}

func (a *App) quit() {
	systray.Quit()
	if a.ctx != nil {
		wailsruntime.Quit(a.ctx)
	}
}
