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
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/pelletier/go-toml/v2"
	wailsruntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

const (
	backendServiceName  = "backend"
	frontendServiceName = "frontend"
	defaultLogLines     = 500
	createNoWindow      = 0x08000000
)

type App struct {
	ctx        context.Context
	root       string
	configMu   sync.RWMutex
	config     Config
	configPath string
	services   map[string]*ManagedService
}

type Config struct {
	Workbench WorkbenchConfig `toml:"workbench" json:"workbench"`
	Backend   ServiceConfig   `toml:"backend" json:"backend"`
	Frontend  ServiceConfig   `toml:"frontend" json:"frontend"`
	Logs      LogConfig       `toml:"logs" json:"logs"`
}

type WorkbenchConfig struct {
	Name      string `toml:"name" json:"name"`
	AutoStart bool   `toml:"auto_start" json:"autoStart"`
}

type ServiceConfig struct {
	Enabled            bool     `toml:"enabled" json:"enabled"`
	Host               string   `toml:"host" json:"host"`
	Port               int      `toml:"port" json:"port"`
	KillOnPortConflict bool     `toml:"kill_on_port_conflict" json:"killOnPortConflict"`
	StartTimeoutSec    int      `toml:"start_timeout_seconds" json:"startTimeoutSeconds"`
	StopTimeoutSec     int      `toml:"stop_timeout_seconds" json:"stopTimeoutSeconds"`
	Workdir            string   `toml:"workdir" json:"workdir"`
	Command            string   `toml:"command" json:"command"`
	Args               []string `toml:"args" json:"args"`
}

type LogConfig struct {
	MaxLines int `toml:"max_lines" json:"maxLines"`
}

type StatusSnapshot struct {
	Name      string `json:"name"`
	Enabled   bool   `json:"enabled"`
	State     string `json:"state"`
	Host      string `json:"host"`
	Port      int    `json:"port"`
	PortPID   int    `json:"portPid"`
	URL       string `json:"url"`
	PID       int    `json:"pid"`
	Uptime    string `json:"uptime"`
	Command   string `json:"command"`
	LastError string `json:"lastError"`
}

type AppStatus struct {
	ProjectRoot string           `json:"projectRoot"`
	ConfigPath  string           `json:"configPath"`
	BackendURL  string           `json:"backendUrl"`
	FrontendURL string           `json:"frontendUrl"`
	Services    []StatusSnapshot `json:"services"`
}

type ManagedService struct {
	name    string
	root    string
	cfg     ServiceConfig
	maxLogs int
	cmd     *exec.Cmd
	running bool
	started time.Time
	logs    []string
	lastErr string
	mu      sync.Mutex
}

func NewApp() (*App, error) {
	root, err := projectRoot()
	if err != nil {
		return nil, err
	}
	configPath := filepath.Join(root, "config.toml")
	cfg, err := loadConfig(configPath)
	if err != nil {
		return nil, err
	}
	app := &App{
		root:       root,
		config:     cfg,
		configPath: configPath,
	}
	app.rebuildServices()
	return app, nil
}

func (a *App) startup(ctx context.Context) {
	a.ctx = ctx
	a.configMu.RLock()
	autoStart := a.config.Workbench.AutoStart
	a.configMu.RUnlock()
	if autoStart {
		_ = a.StartAll()
	}
}

func (a *App) shutdown(ctx context.Context) {
	_ = a.StopAll()
}

func (a *App) GetConfig() Config {
	a.configMu.RLock()
	defer a.configMu.RUnlock()
	return a.config
}

func (a *App) GetConfigText() (string, error) {
	data, err := os.ReadFile(a.configPath)
	if err != nil {
		return "", err
	}
	return string(data), nil
}

func (a *App) SaveConfigText(value string) error {
	var cfg Config
	if err := toml.Unmarshal([]byte(value), &cfg); err != nil {
		return fmt.Errorf("invalid TOML: %w", err)
	}
	normalizeConfig(&cfg)
	data, err := toml.Marshal(cfg)
	if err != nil {
		return err
	}
	if err := os.WriteFile(a.configPath, data, 0o644); err != nil {
		return err
	}
	a.configMu.Lock()
	a.config = cfg
	a.configMu.Unlock()
	a.rebuildServices()
	a.emitStatus()
	return nil
}

func (a *App) GetStatus() AppStatus {
	a.configMu.RLock()
	backend := a.config.Backend
	frontend := a.config.Frontend
	a.configMu.RUnlock()

	return AppStatus{
		ProjectRoot: a.root,
		ConfigPath:  a.configPath,
		BackendURL:  serviceURL(backend),
		FrontendURL: serviceURL(frontend),
		Services: []StatusSnapshot{
			a.services[backendServiceName].snapshot(),
			a.services[frontendServiceName].snapshot(),
		},
	}
}

func (a *App) StartAll() error {
	var errs []string
	for _, name := range []string{backendServiceName, frontendServiceName} {
		if err := a.StartService(name); err != nil {
			errs = append(errs, fmt.Sprintf("%s: %v", name, err))
		}
	}
	if len(errs) > 0 {
		return errors.New(strings.Join(errs, "; "))
	}
	return nil
}

func (a *App) StopAll() error {
	for _, name := range []string{frontendServiceName, backendServiceName} {
		if svc := a.services[name]; svc != nil {
			svc.stop()
		}
	}
	a.emitStatus()
	return nil
}

func (a *App) RestartAll() error {
	_ = a.StopAll()
	return a.StartAll()
}

func (a *App) ForceRestartAll() error {
	_ = a.StopAll()
	var errs []string
	for _, name := range []string{backendServiceName, frontendServiceName} {
		if err := a.ForceStartService(name); err != nil {
			errs = append(errs, fmt.Sprintf("%s: %v", name, err))
		}
	}
	if len(errs) > 0 {
		return errors.New(strings.Join(errs, "; "))
	}
	return nil
}

func (a *App) StartService(name string) error {
	svc, err := a.service(name)
	if err != nil {
		return err
	}
	err = svc.start(a.envFor(name), false)
	a.emitStatus()
	return err
}

func (a *App) ForceStartService(name string) error {
	svc, err := a.service(name)
	if err != nil {
		return err
	}
	err = svc.start(a.envFor(name), true)
	a.emitStatus()
	return err
}

func (a *App) StopService(name string) error {
	svc, err := a.service(name)
	if err != nil {
		return err
	}
	svc.stop()
	a.emitStatus()
	return nil
}

func (a *App) RestartService(name string) error {
	if err := a.StopService(name); err != nil {
		return err
	}
	return a.StartService(name)
}

func (a *App) ForceRestartService(name string) error {
	if err := a.StopService(name); err != nil {
		return err
	}
	return a.ForceStartService(name)
}

func (a *App) GetLogs(name string) ([]string, error) {
	svc, err := a.service(name)
	if err != nil {
		return nil, err
	}
	return svc.tail(), nil
}

func (a *App) service(name string) (*ManagedService, error) {
	svc := a.services[name]
	if svc == nil {
		return nil, fmt.Errorf("unknown service: %s", name)
	}
	return svc, nil
}

func (a *App) rebuildServices() {
	a.configMu.RLock()
	cfg := a.config
	a.configMu.RUnlock()
	maxLogs := cfg.Logs.MaxLines
	if maxLogs <= 0 {
		maxLogs = defaultLogLines
	}
	if a.services == nil {
		a.services = map[string]*ManagedService{
			backendServiceName:  newManagedService(backendServiceName, a.root, cfg.Backend, maxLogs),
			frontendServiceName: newManagedService(frontendServiceName, a.root, cfg.Frontend, maxLogs),
		}
		return
	}
	if svc := a.services[backendServiceName]; svc != nil {
		svc.updateConfig(cfg.Backend, maxLogs)
	} else {
		a.services[backendServiceName] = newManagedService(backendServiceName, a.root, cfg.Backend, maxLogs)
	}
	if svc := a.services[frontendServiceName]; svc != nil {
		svc.updateConfig(cfg.Frontend, maxLogs)
	} else {
		a.services[frontendServiceName] = newManagedService(frontendServiceName, a.root, cfg.Frontend, maxLogs)
	}
}

func (a *App) envFor(name string) []string {
	a.configMu.RLock()
	cfg := a.config
	a.configMu.RUnlock()
	env := os.Environ()
	backendURL := serviceURL(cfg.Backend)
	env = append(env,
		"LIANG_BACKEND_URL="+backendURL,
		"LIANG_BACKEND_HOST="+cfg.Backend.Host,
		"LIANG_BACKEND_PORT="+strconv.Itoa(cfg.Backend.Port),
		"LIANG_FRONTEND_HOST="+cfg.Frontend.Host,
		"LIANG_FRONTEND_PORT="+strconv.Itoa(cfg.Frontend.Port),
	)
	return env
}

func (a *App) emitStatus() {
	if a.ctx != nil {
		wailsruntime.EventsEmit(a.ctx, "status:update", a.GetStatus())
	}
}

func newManagedService(name, root string, cfg ServiceConfig, maxLogs int) *ManagedService {
	return &ManagedService{
		name:    name,
		root:    root,
		cfg:     cfg,
		maxLogs: maxLogs,
	}
}

func (s *ManagedService) updateConfig(cfg ServiceConfig, maxLogs int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.cfg = cfg
	s.maxLogs = maxLogs
	if len(s.logs) > s.maxLogs {
		s.logs = s.logs[len(s.logs)-s.maxLogs:]
	}
}

func (s *ManagedService) start(env []string, forceKillPort bool) error {
	s.mu.Lock()
	if s.running && s.cmd != nil && s.cmd.Process != nil {
		s.mu.Unlock()
		return nil
	}
	cfg := s.cfg
	s.mu.Unlock()

	if !cfg.Enabled {
		return fmt.Errorf("%s is disabled", s.name)
	}
	if cfg.Command == "" {
		return fmt.Errorf("%s command is empty", s.name)
	}
	if cfg.Port <= 0 || cfg.Port > 65535 {
		return fmt.Errorf("%s port is invalid: %d", s.name, cfg.Port)
	}
	if owner := portOwner(cfg.Host, cfg.Port); owner.Open {
		if forceKillPort || cfg.KillOnPortConflict {
			if owner.PID <= 0 {
				err := fmt.Errorf("%s port %s:%d is open but owner PID could not be resolved", s.name, cfg.Host, cfg.Port)
				s.setError(err.Error())
				return err
			}
			if !canTerminatePID(owner.PID) {
				err := fmt.Errorf("%s refusing to terminate protected pid %d on %s:%d", s.name, owner.PID, cfg.Host, cfg.Port)
				s.setError(err.Error())
				return err
			}
			if err := killProcessTree(owner.PID); err != nil {
				s.setError(err.Error())
				return fmt.Errorf("%s failed to terminate port owner pid %d: %w", s.name, owner.PID, err)
			}
			s.addLog("manager", fmt.Sprintf("terminated port owner pid %d on %s:%d", owner.PID, cfg.Host, cfg.Port))
			if err := waitForPortClosed(cfg.Host, cfg.Port, 5*time.Second); err != nil {
				s.setError(err.Error())
				return err
			}
		} else {
			s.addLog("manager", fmt.Sprintf("port %s:%d is already open by pid %d; treating it as an external service", cfg.Host, cfg.Port, owner.PID))
			s.mu.Lock()
			s.lastErr = ""
			s.mu.Unlock()
			return nil
		}
	}

	workdir := s.resolvePath(cfg.Workdir)
	if stat, err := os.Stat(workdir); err != nil || !stat.IsDir() {
		if err == nil {
			err = fmt.Errorf("%s is not a directory", workdir)
		}
		s.setError(err.Error())
		return fmt.Errorf("%s workdir unavailable: %w", s.name, err)
	}
	command, err := s.resolveCommand(cfg.Command)
	if err != nil {
		s.setError(err.Error())
		return err
	}
	args := s.expandArgs(cfg.Args)
	cmd := exec.Command(command, args...)
	cmd.Dir = workdir
	cmd.Env = env
	if runtime.GOOS == "windows" {
		hideCommandWindow(cmd)
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		s.setError(err.Error())
		return err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		s.setError(err.Error())
		return err
	}
	if err := cmd.Start(); err != nil {
		s.setError(err.Error())
		return err
	}

	s.mu.Lock()
	s.cmd = cmd
	s.running = true
	s.started = time.Now()
	s.lastErr = ""
	s.mu.Unlock()
	s.addLog("manager", "started: "+command+" "+strings.Join(args, " "))

	go s.pipeLogs("stdout", stdout)
	go s.pipeLogs("stderr", stderr)
	go func() {
		err := cmd.Wait()
		s.mu.Lock()
		s.running = false
		s.cmd = nil
		if err != nil {
			s.lastErr = err.Error()
		}
		s.mu.Unlock()
		if err != nil {
			s.addLog("manager", "exited: "+err.Error())
			return
		}
		s.addLog("manager", "exited")
	}()

	if err := s.waitForReady(time.Duration(cfg.StartTimeoutSec) * time.Second); err != nil {
		s.setError(err.Error())
		s.stop()
		return err
	}
	s.addLog("manager", fmt.Sprintf("ready on %s:%d", cfg.Host, cfg.Port))
	return nil
}

func (s *ManagedService) stop() {
	s.mu.Lock()
	cmd := s.cmd
	running := s.running
	cfg := s.cfg
	s.mu.Unlock()
	if !running || cmd == nil || cmd.Process == nil {
		return
	}
	pid := cmd.Process.Pid
	if runtime.GOOS == "windows" {
		_ = runHelper("taskkill", "/PID", strconv.Itoa(pid), "/T", "/F")
	} else {
		_ = cmd.Process.Kill()
	}
	s.addLog("manager", fmt.Sprintf("stopped pid %d", pid))
	if err := waitForPortClosed(cfg.Host, cfg.Port, time.Duration(cfg.StopTimeoutSec)*time.Second); err != nil {
		s.addLog("manager", err.Error())
	}
}

func (s *ManagedService) snapshot() StatusSnapshot {
	s.mu.Lock()
	running := s.running
	started := s.started
	pid := 0
	if running && s.cmd != nil && s.cmd.Process != nil {
		pid = s.cmd.Process.Pid
	}
	lastErr := s.lastErr
	cfg := s.cfg
	s.mu.Unlock()

	state := "stopped"
	portPID := 0
	if !cfg.Enabled {
		state = "disabled"
	} else if running {
		state = "running"
	} else {
		owner := portOwner(cfg.Host, cfg.Port)
		if owner.Open {
			state = "external-port-open"
			portPID = owner.PID
		}
	}
	uptime := ""
	if running && !started.IsZero() {
		uptime = time.Since(started).Round(time.Second).String()
	}
	return StatusSnapshot{
		Name:      s.name,
		Enabled:   cfg.Enabled,
		State:     state,
		Host:      cfg.Host,
		Port:      cfg.Port,
		PortPID:   portPID,
		URL:       serviceURL(cfg),
		PID:       pid,
		Uptime:    uptime,
		Command:   cfg.Command + " " + strings.Join(s.expandArgs(cfg.Args), " "),
		LastError: lastErr,
	}
}

func (s *ManagedService) isRunning() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.running
}

func (s *ManagedService) waitForReady(timeout time.Duration) error {
	if timeout <= 0 {
		timeout = 25 * time.Second
	}
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if portOpen(s.cfg.Host, s.cfg.Port) {
			return nil
		}
		if !s.isRunning() {
			return fmt.Errorf("%s exited before opening %s:%d", s.name, s.cfg.Host, s.cfg.Port)
		}
		time.Sleep(200 * time.Millisecond)
	}
	return fmt.Errorf("%s did not open %s:%d within %s", s.name, s.cfg.Host, s.cfg.Port, timeout)
}

func (s *ManagedService) pipeLogs(stream string, r io.Reader) {
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for scanner.Scan() {
		s.addLog(stream, scanner.Text())
	}
	if err := scanner.Err(); err != nil {
		s.addLog("manager", "log pipe error: "+err.Error())
	}
}

func (s *ManagedService) addLog(source, line string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	entry := fmt.Sprintf("%s [%s] %s", time.Now().Format("15:04:05"), source, line)
	s.logs = append(s.logs, entry)
	if len(s.logs) > s.maxLogs {
		s.logs = s.logs[len(s.logs)-s.maxLogs:]
	}
}

func (s *ManagedService) tail() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string{}, s.logs...)
}

func (s *ManagedService) setError(value string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.lastErr = value
	s.logs = append(s.logs, fmt.Sprintf("%s [manager] %s", time.Now().Format("15:04:05"), value))
	if len(s.logs) > s.maxLogs {
		s.logs = s.logs[len(s.logs)-s.maxLogs:]
	}
}

func (s *ManagedService) resolvePath(value string) string {
	if value == "" || value == "." {
		return s.root
	}
	if filepath.IsAbs(value) {
		return value
	}
	return filepath.Join(s.root, value)
}

func (s *ManagedService) resolveCommand(value string) (string, error) {
	expanded := s.expand(value)
	if filepath.IsAbs(expanded) || strings.ContainsAny(expanded, `\/`) {
		path := expanded
		if !filepath.IsAbs(path) {
			path = filepath.Join(s.root, path)
		}
		if _, err := os.Stat(path); err != nil {
			return "", fmt.Errorf("%s executable not found: %s", s.name, path)
		}
		return path, nil
	}
	path, err := exec.LookPath(expanded)
	if err != nil {
		return "", fmt.Errorf("%s executable not found in PATH: %s", s.name, expanded)
	}
	return path, nil
}

func (s *ManagedService) expandArgs(values []string) []string {
	args := make([]string, 0, len(values))
	for _, value := range values {
		args = append(args, s.expand(value))
	}
	return args
}

func (s *ManagedService) expand(value string) string {
	cfg := s.cfg
	replacements := map[string]string{
		"{root}": s.root,
		"{host}": cfg.Host,
		"{port}": strconv.Itoa(cfg.Port),
	}
	for key, replacement := range replacements {
		value = strings.ReplaceAll(value, key, replacement)
	}
	return value
}

func loadConfig(path string) (Config, error) {
	if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		cfg := defaultConfig()
		data, err := toml.Marshal(cfg)
		if err != nil {
			return Config{}, err
		}
		if err := os.WriteFile(path, data, 0o644); err != nil {
			return Config{}, err
		}
		return cfg, nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return Config{}, err
	}
	var cfg Config
	if err := toml.Unmarshal(data, &cfg); err != nil {
		return Config{}, err
	}
	normalizeConfig(&cfg)
	return cfg, nil
}

func defaultConfig() Config {
	cfg := Config{
		Workbench: WorkbenchConfig{
			Name:      "Liang Trading Workbench",
			AutoStart: false,
		},
		Backend: ServiceConfig{
			Enabled:            true,
			Host:               "127.0.0.1",
			Port:               8000,
			KillOnPortConflict: false,
			StartTimeoutSec:    25,
			StopTimeoutSec:     10,
			Workdir:            ".",
			Command:            `.\.venv\Scripts\python.exe`,
			Args:               []string{"-m", "uvicorn", "spot_mvp.api:app", "--host", "{host}", "--port", "{port}"},
		},
		Frontend: ServiceConfig{
			Enabled:            true,
			Host:               "127.0.0.1",
			Port:               7586,
			KillOnPortConflict: false,
			StartTimeoutSec:    25,
			StopTimeoutSec:     10,
			Workdir:            "frontend",
			Command:            "npm.cmd",
			Args:               []string{"run", "dev"},
		},
		Logs: LogConfig{MaxLines: defaultLogLines},
	}
	normalizeConfig(&cfg)
	return cfg
}

func normalizeConfig(cfg *Config) {
	defaults := defaultConfigNoNormalize()
	if cfg.Workbench.Name == "" {
		cfg.Workbench.Name = defaults.Workbench.Name
	}
	normalizeService(&cfg.Backend, defaults.Backend)
	normalizeService(&cfg.Frontend, defaults.Frontend)
	if cfg.Logs.MaxLines <= 0 {
		cfg.Logs.MaxLines = defaults.Logs.MaxLines
	}
}

func defaultConfigNoNormalize() Config {
	return Config{
		Workbench: WorkbenchConfig{Name: "Liang Trading Workbench"},
		Backend: ServiceConfig{
			Enabled:            true,
			Host:               "127.0.0.1",
			Port:               8000,
			KillOnPortConflict: false,
			StartTimeoutSec:    25,
			StopTimeoutSec:     10,
			Workdir:            ".",
			Command:            `.\.venv\Scripts\python.exe`,
			Args:               []string{"-m", "uvicorn", "spot_mvp.api:app", "--host", "{host}", "--port", "{port}"},
		},
		Frontend: ServiceConfig{
			Enabled:            true,
			Host:               "127.0.0.1",
			Port:               7586,
			KillOnPortConflict: false,
			StartTimeoutSec:    25,
			StopTimeoutSec:     10,
			Workdir:            "frontend",
			Command:            "npm.cmd",
			Args:               []string{"run", "dev"},
		},
		Logs: LogConfig{MaxLines: defaultLogLines},
	}
}

func normalizeService(cfg *ServiceConfig, defaults ServiceConfig) {
	if cfg.Host == "" {
		cfg.Host = defaults.Host
	}
	if cfg.Port == 0 {
		cfg.Port = defaults.Port
	}
	if cfg.Workdir == "" {
		cfg.Workdir = defaults.Workdir
	}
	if cfg.StartTimeoutSec <= 0 {
		cfg.StartTimeoutSec = defaults.StartTimeoutSec
	}
	if cfg.StopTimeoutSec <= 0 {
		cfg.StopTimeoutSec = defaults.StopTimeoutSec
	}
	if cfg.Command == "" {
		cfg.Command = defaults.Command
	}
	if len(cfg.Args) == 0 {
		cfg.Args = defaults.Args
	}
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

func serviceURL(cfg ServiceConfig) string {
	host := cfg.Host
	if host == "" {
		host = "127.0.0.1"
	}
	return fmt.Sprintf("http://%s:%d", host, cfg.Port)
}

func portOpen(host string, port int) bool {
	return portOwner(host, port).Open
}

type PortOwner struct {
	Open bool
	PID  int
}

func portOwner(host string, port int) PortOwner {
	if host == "" {
		host = "127.0.0.1"
	}
	conn, err := net.DialTimeout("tcp", net.JoinHostPort(host, strconv.Itoa(port)), 150*time.Millisecond)
	if err != nil {
		return PortOwner{}
	}
	_ = conn.Close()
	return PortOwner{Open: true, PID: portOwnerPID(host, port)}
}

func portOwnerPID(host string, port int) int {
	if runtime.GOOS != "windows" {
		return 0
	}
	cmd := exec.Command(
		"powershell.exe",
		"-NoProfile",
		"-Command",
		fmt.Sprintf("(Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess)", port),
	)
	hideCommandWindow(cmd)
	output, err := cmd.Output()
	if err != nil {
		return portOwnerPIDNetstat(port)
	}
	pid, err := strconv.Atoi(strings.TrimSpace(string(output)))
	if err != nil {
		return portOwnerPIDNetstat(port)
	}
	return pid
}

func portOwnerPIDNetstat(port int) int {
	if runtime.GOOS != "windows" {
		return 0
	}
	cmd := exec.Command("netstat.exe", "-ano", "-p", "tcp")
	hideCommandWindow(cmd)
	output, err := cmd.Output()
	if err != nil {
		return 0
	}
	needle := ":" + strconv.Itoa(port)
	for _, line := range strings.Split(string(output), "\n") {
		fields := strings.Fields(line)
		if len(fields) < 5 || !strings.EqualFold(fields[0], "TCP") {
			continue
		}
		if !strings.Contains(fields[1], needle) || !strings.EqualFold(fields[3], "LISTENING") {
			continue
		}
		pid, err := strconv.Atoi(fields[4])
		if err == nil {
			return pid
		}
	}
	return 0
}

func canTerminatePID(pid int) bool {
	if pid <= 4 {
		return false
	}
	return pid != os.Getpid()
}

func killProcessTree(pid int) error {
	if pid <= 0 {
		return errors.New("invalid pid")
	}
	if runtime.GOOS == "windows" {
		return runHelper("taskkill", "/PID", strconv.Itoa(pid), "/T", "/F")
	}
	return runHelper("kill", "-TERM", strconv.Itoa(pid))
}

func waitForPortClosed(host string, port int, timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if !portOpen(host, port) {
			return nil
		}
		time.Sleep(150 * time.Millisecond)
	}
	return fmt.Errorf("port %s:%d remained open after waiting %s", host, port, timeout)
}

func runHelper(name string, args ...string) error {
	cmd := exec.Command(name, args...)
	hideCommandWindow(cmd)
	return cmd.Run()
}

func hideCommandWindow(cmd *exec.Cmd) {
	if runtime.GOOS == "windows" {
		cmd.SysProcAttr = &syscall.SysProcAttr{
			HideWindow:    true,
			CreationFlags: createNoWindow,
		}
	}
}
