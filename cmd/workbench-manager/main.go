package main

import (
	"embed"
	"fmt"
	"os"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
)

//go:embed all:frontend/dist
var assets embed.FS

//go:embed icon.ico
var trayIcon []byte

func main() {
	app, err := NewApp()
	if err != nil {
		fmt.Fprintf(os.Stderr, "failed to create app: %v\n", err)
		os.Exit(1)
	}

	err = wails.Run(&options.App{
		Title:     "Liang Workbench Manager",
		Width:     1120,
		Height:    760,
		MinWidth:  920,
		MinHeight: 620,
		// Closing the window hides it to the system tray instead of quitting, so
		// the manager keeps supervising backend/frontend in the background.
		HideWindowOnClose: true,
		AssetServer: &assetserver.Options{
			Assets: assets,
		},
		OnStartup:  app.startup,
		OnShutdown: app.shutdown,
		Bind: []interface{}{
			app,
		},
	})
	if err != nil {
		fmt.Fprintf(os.Stderr, "app exited with error: %v\n", err)
		os.Exit(1)
	}
}
