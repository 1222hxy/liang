package main

import (
	"context"

	"liang/internal/manager"

	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// App is the thin Wails binding layer. All service lifecycle logic lives in the
// shared manager package; App only forwards calls and bridges status updates
// onto the Wails event bus.
type App struct {
	ctx context.Context
	mgr *manager.Manager
}

func NewApp() (*App, error) {
	mgr, err := manager.New()
	if err != nil {
		return nil, err
	}
	app := &App{mgr: mgr}
	mgr.OnStatusChange = app.emitStatus
	return app, nil
}

func (a *App) startup(ctx context.Context) {
	a.ctx = ctx
	startMemoryReclaimer(ctx)
	a.startTray()
	if a.mgr.AutoStart() {
		_ = a.mgr.StartAll()
	}
}

func (a *App) shutdown(ctx context.Context) {
	_ = a.mgr.StopAll()
}

func (a *App) emitStatus() {
	if a.ctx != nil {
		wailsruntime.EventsEmit(a.ctx, "status:update", a.mgr.Status())
	}
}

// --- Wails-bound methods (called from the Vue frontend) ---

func (a *App) GetConfig() manager.Config             { return a.mgr.Config() }
func (a *App) GetConfigText() (string, error)        { return a.mgr.ConfigText() }
func (a *App) SaveConfigText(value string) error     { return a.mgr.SaveConfigText(value) }
func (a *App) GetStatus() manager.AppStatus          { return a.mgr.Status() }
func (a *App) GetLogs(name string) ([]string, error) { return a.mgr.Logs(name) }

func (a *App) StartAll() error        { return a.mgr.StartAll() }
func (a *App) StopAll() error         { return a.mgr.StopAll() }
func (a *App) RestartAll() error      { return a.mgr.RestartAll() }
func (a *App) ForceRestartAll() error { return a.mgr.ForceRestartAll() }

func (a *App) StartService(name string) error        { return a.mgr.StartService(name) }
func (a *App) ForceStartService(name string) error   { return a.mgr.ForceStartService(name) }
func (a *App) StopService(name string) error         { return a.mgr.StopService(name) }
func (a *App) RestartService(name string) error      { return a.mgr.RestartService(name) }
func (a *App) ForceRestartService(name string) error { return a.mgr.ForceRestartService(name) }
