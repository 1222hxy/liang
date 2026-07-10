package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strings"
	"syscall"

	"liang/internal/manager"
)

func main() {
	mgr, err := manager.New()
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		os.Exit(1)
	}

	startMemoryReclaimer()

	ctx, stopSignals := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stopSignals()
	go func() {
		<-ctx.Done()
		_ = mgr.StopAll()
		os.Exit(0)
	}()

	runTUI(mgr)
}

func runTUI(mgr *manager.Manager) {
	reader := bufio.NewReader(os.Stdin)
	selected := manager.BackendServiceName

	for {
		draw(mgr, selected)
		fmt.Print("command> ")
		text, err := reader.ReadString('\n')
		if err != nil && !errors.Is(err, io.EOF) {
			fmt.Printf("read command failed: %v\n", err)
			continue
		}
		command := strings.ToLower(strings.TrimSpace(text))

		switch command {
		case "s", "start":
			_ = mgr.StartAll()
		case "p", "pause", "stop":
			_ = mgr.StopAll()
		case "r", "restart":
			_ = mgr.RestartAll()
		case "b", "backend":
			toggle(mgr, manager.BackendServiceName)
		case "f", "frontend":
			toggle(mgr, manager.FrontendServiceName)
		case "l", "collector":
			toggle(mgr, manager.CollectorServiceName)
		case "1":
			selected = manager.BackendServiceName
		case "2":
			selected = manager.CollectorServiceName
		case "3":
			selected = manager.FrontendServiceName
		case "c", "clear":
			mgr.ClearLogs(selected)
		case "q", "quit", "exit":
			_ = mgr.StopAll()
			clearScreen()
			return
		case "":
			// Refresh only.
		default:
			// Unknown command; the redraw will simply show current state.
		}

		if err != nil && errors.Is(err, io.EOF) {
			_ = mgr.StopAll()
			clearScreen()
			return
		}
	}
}

func draw(mgr *manager.Manager, selected string) {
	clearScreen()
	status := mgr.Status()

	fmt.Println("Liang Workbench TUI")
	fmt.Println(strings.Repeat("=", 72))
	fmt.Printf("project: %s\n", status.ProjectRoot)
	fmt.Printf("backend:  %s/api/health\n", status.BackendURL)
	fmt.Printf("collector:%s/health\n", status.CollectorURL)
	fmt.Printf("frontend: %s\n\n", status.FrontendURL)

	fmt.Println("Services")
	for i, svc := range status.Services {
		marker := " "
		if svc.Name == selected {
			marker = ">"
		}
		pid := "-"
		if svc.PID > 0 {
			pid = fmt.Sprint(svc.PID)
		}
		uptime := svc.Uptime
		if uptime == "" {
			uptime = "-"
		}
		fmt.Printf("%s %d. %-8s %-18s pid=%-8s uptime=%s\n",
			marker, i+1, svc.Name, svc.State, pid, uptime)
		if svc.LastError != "" {
			fmt.Printf("      last error: %s\n", svc.LastError)
		}
	}

	fmt.Println()
	fmt.Println("Commands: s=start all  p=pause all  r=restart all  b=backend  l=collector  f=frontend  1/2/3=logs  c=clear logs  q=quit")
	fmt.Println(strings.Repeat("-", 72))
	fmt.Printf("Logs: %s\n", selected)
	logs, _ := mgr.Logs(selected)
	for _, line := range tail(logs, 16) {
		fmt.Println(line)
	}
	fmt.Println(strings.Repeat("-", 72))
}

func toggle(mgr *manager.Manager, name string) {
	for _, svc := range mgr.Status().Services {
		if svc.Name == name && svc.State == "running" {
			_ = mgr.StopService(name)
			return
		}
	}
	_ = mgr.StartService(name)
}

func tail(lines []string, n int) []string {
	if len(lines) <= n {
		return lines
	}
	return lines[len(lines)-n:]
}

func clearScreen() {
	fmt.Print("\033[2J\033[H")
}
