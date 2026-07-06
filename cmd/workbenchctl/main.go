package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	backendPort  = "8000"
	frontendPort = "5173"
	maxLogLines  = 200
)

type service struct {
	name string
	dir  string
	port string
	args []string

	mu        sync.Mutex
	cmd       *exec.Cmd
	running   bool
	startedAt time.Time
	logs      []string
}

func main() {
	root, err := projectRoot()
	if err != nil {
		fmt.Fprintf(os.Stderr, "error: %v\n", err)
		os.Exit(1)
	}

	backend := &service{
		name: "backend",
		dir:  root,
		port: backendPort,
		args: []string{pythonPath(root), "-m", "uvicorn", "spot_mvp.api:app", "--host", "127.0.0.1", "--port", backendPort},
	}
	frontend := &service{
		name: "frontend",
		dir:  filepath.Join(root, "frontend"),
		port: frontendPort,
		args: append([]string{npmPath()}, "run", "dev", "--", "--host", "127.0.0.1", "--port", frontendPort),
	}
	services := []*service{backend, frontend}

	ctx, stopSignals := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stopSignals()
	go func() {
		<-ctx.Done()
		stopAll(services)
		os.Exit(0)
	}()

	runTUI(root, services)
}

func runTUI(root string, services []*service) {
	reader := bufio.NewReader(os.Stdin)
	selected := 0

	for {
		draw(root, services, selected)
		fmt.Print("command> ")
		text, err := reader.ReadString('\n')
		if err != nil && !errors.Is(err, io.EOF) {
			fmt.Printf("read command failed: %v\n", err)
			continue
		}
		command := strings.ToLower(strings.TrimSpace(text))

		switch command {
		case "s", "start":
			for _, svc := range services {
				if err := svc.start(); err != nil {
					svc.addLog("manager: start failed: " + err.Error())
				}
			}
		case "p", "pause", "stop":
			stopAll(services)
		case "r", "restart":
			stopAll(services)
			for _, svc := range services {
				if err := svc.start(); err != nil {
					svc.addLog("manager: start failed: " + err.Error())
				}
			}
		case "b", "backend":
			toggle(services[0])
		case "f", "frontend":
			toggle(services[1])
		case "1":
			selected = 0
		case "2":
			selected = 1
		case "c", "clear":
			services[selected].clearLogs()
		case "q", "quit", "exit":
			stopAll(services)
			clearScreen()
			return
		case "":
			// Refresh only.
		default:
			services[selected].addLog("manager: unknown command " + command)
		}
	}
}

func draw(root string, services []*service, selected int) {
	clearScreen()
	fmt.Println("Liang Workbench TUI")
	fmt.Println(strings.Repeat("=", 72))
	fmt.Printf("project: %s\n", root)
	fmt.Printf("backend:  http://127.0.0.1:%s/api/health\n", backendPort)
	fmt.Printf("frontend: http://127.0.0.1:%s\n\n", frontendPort)

	fmt.Println("Services")
	for i, svc := range services {
		marker := " "
		if i == selected {
			marker = ">"
		}
		fmt.Printf("%s %d. %-8s %-18s pid=%-8s uptime=%s\n",
			marker, i+1, svc.name, svc.status(), svc.pidText(), svc.uptime())
	}

	fmt.Println()
	fmt.Println("Commands: s=start all  p=pause all  r=restart all  b=backend  f=frontend  1/2=logs  c=clear logs  q=quit")
	fmt.Println(strings.Repeat("-", 72))
	fmt.Printf("Logs: %s\n", services[selected].name)
	for _, line := range services[selected].tail(16) {
		fmt.Println(line)
	}
	fmt.Println(strings.Repeat("-", 72))
}

func (s *service) start() error {
	s.mu.Lock()
	if s.running && s.cmd != nil && s.cmd.Process != nil {
		s.mu.Unlock()
		return nil
	}
	if len(s.args) == 0 {
		s.mu.Unlock()
		return errors.New("empty command")
	}
	name := s.args[0]
	args := append([]string{}, s.args[1:]...)
	s.mu.Unlock()

	if err := validateExecutable(name); err != nil {
		return err
	}
	if _, err := os.Stat(s.dir); err != nil {
		return fmt.Errorf("working directory unavailable: %w", err)
	}

	cmd := exec.Command(name, args...)
	cmd.Dir = s.dir
	cmd.Env = os.Environ()
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		return err
	}
	if runtime.GOOS == "windows" {
		cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	}

	if err := cmd.Start(); err != nil {
		return err
	}

	s.mu.Lock()
	s.cmd = cmd
	s.running = true
	s.startedAt = time.Now()
	s.mu.Unlock()

	s.addLog("manager: started " + strings.Join(s.args, " "))
	go s.pipeLogs(stdout)
	go s.pipeLogs(stderr)
	go func() {
		err := cmd.Wait()
		s.mu.Lock()
		s.running = false
		s.mu.Unlock()
		if err != nil {
			s.addLog("manager: exited: " + err.Error())
			return
		}
		s.addLog("manager: exited")
	}()
	return nil
}

func (s *service) stop() {
	s.mu.Lock()
	cmd := s.cmd
	running := s.running
	s.mu.Unlock()

	if !running || cmd == nil || cmd.Process == nil {
		return
	}
	pid := cmd.Process.Pid
	if runtime.GOOS == "windows" {
		kill := exec.Command("taskkill", "/PID", fmt.Sprint(pid), "/T", "/F")
		_ = kill.Run()
	} else {
		_ = cmd.Process.Kill()
	}
	s.addLog(fmt.Sprintf("manager: paused pid %d", pid))
}

func (s *service) status() string {
	s.mu.Lock()
	running := s.running
	s.mu.Unlock()

	if running {
		return "running"
	}
	if portOpen(s.port) {
		return "external-port-open"
	}
	return "paused"
}

func (s *service) pidText() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.running || s.cmd == nil || s.cmd.Process == nil {
		return "-"
	}
	return fmt.Sprint(s.cmd.Process.Pid)
}

func (s *service) uptime() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.running || s.startedAt.IsZero() {
		return "-"
	}
	return time.Since(s.startedAt).Round(time.Second).String()
}

func (s *service) pipeLogs(r io.Reader) {
	scanner := bufio.NewScanner(r)
	for scanner.Scan() {
		s.addLog(scanner.Text())
	}
	if err := scanner.Err(); err != nil {
		s.addLog("manager: log pipe error: " + err.Error())
	}
}

func (s *service) addLog(line string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	prefix := time.Now().Format("15:04:05") + " "
	s.logs = append(s.logs, prefix+line)
	if len(s.logs) > maxLogLines {
		s.logs = s.logs[len(s.logs)-maxLogLines:]
	}
}

func (s *service) clearLogs() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.logs = nil
}

func (s *service) tail(n int) []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.logs) <= n {
		return append([]string{}, s.logs...)
	}
	return append([]string{}, s.logs[len(s.logs)-n:]...)
}

func toggle(s *service) {
	s.mu.Lock()
	running := s.running
	s.mu.Unlock()
	if running {
		s.stop()
		return
	}
	if err := s.start(); err != nil {
		s.addLog("manager: start failed: " + err.Error())
	}
}

func stopAll(services []*service) {
	for _, svc := range services {
		svc.stop()
	}
}

func clearScreen() {
	fmt.Print("\033[2J\033[H")
}

func projectRoot() (string, error) {
	wd, err := os.Getwd()
	if err != nil {
		return "", err
	}
	for {
		if exists(filepath.Join(wd, "spot_mvp")) && exists(filepath.Join(wd, "frontend")) {
			return wd, nil
		}
		parent := filepath.Dir(wd)
		if parent == wd {
			return "", errors.New("could not find project root with spot_mvp and frontend directories")
		}
		wd = parent
	}
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func pythonPath(root string) string {
	if runtime.GOOS == "windows" {
		return filepath.Join(root, ".venv", "Scripts", "python.exe")
	}
	return filepath.Join(root, ".venv", "bin", "python")
}

func npmPath() string {
	if runtime.GOOS == "windows" {
		return "npm.cmd"
	}
	return "npm"
}

func validateExecutable(path string) error {
	if strings.ContainsRune(path, os.PathSeparator) || filepath.IsAbs(path) {
		if _, err := os.Stat(path); err != nil {
			return fmt.Errorf("executable not found: %s", path)
		}
		return nil
	}
	if _, err := exec.LookPath(path); err != nil {
		return fmt.Errorf("executable not found in PATH: %s", path)
	}
	return nil
}

func portOpen(port string) bool {
	conn, err := net.DialTimeout("tcp", "127.0.0.1:"+port, 150*time.Millisecond)
	if err != nil {
		return false
	}
	_ = conn.Close()
	return true
}
