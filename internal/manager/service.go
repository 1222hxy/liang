package manager

import (
	"bufio"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	restartBackoffInitial      = 1 * time.Second
	restartBackoffMax          = 30 * time.Second
	restartStableThreshold     = 30 * time.Second
	maxConsecutiveRestartFails = 8
)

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

// Service supervises a single managed child process (backend or frontend).
type Service struct {
	name string
	root string

	// launchMu serializes start/stop lifecycle transitions so that
	// check-then-act sequences (is-it-running? then spawn) are atomic.
	// It must never be held while blocking on process I/O.
	launchMu sync.Mutex

	mu           sync.Mutex
	cfg          ServiceConfig
	maxLogs      int
	env          []string      // captured at launch, reused by supervised restarts
	cmd          *exec.Cmd
	running      bool
	started      time.Time
	gen          uint64        // incremented on every launch; reapers capture their own gen
	stopping     bool          // set by stop() so the reaper knows an exit is intentional
	done         chan struct{} // closed by the reaper of the current generation
	readyOnce    bool          // true once the process has reached its port at least once
	restartFails int           // consecutive supervised-restart failures
	restartTimer *time.Timer   // pending supervised restart, cancelable by stop()
	logs         []string
	lastErr      string
}

func newService(name, root string, cfg ServiceConfig, maxLogs int) *Service {
	return &Service{
		name:    name,
		root:    root,
		cfg:     cfg,
		maxLogs: maxLogs,
	}
}

func (s *Service) updateConfig(cfg ServiceConfig, maxLogs int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.cfg = cfg
	s.maxLogs = maxLogs
	if len(s.logs) > s.maxLogs {
		s.logs = s.logs[len(s.logs)-s.maxLogs:]
	}
}

func (s *Service) start(env []string, forceKillPort bool) error {
	s.launchMu.Lock()
	defer s.launchMu.Unlock()
	return s.launchLocked(env, forceKillPort)
}

// launchLocked spawns the managed process. The caller must hold launchMu, which
// makes the "is it running? then spawn" sequence atomic and serializes it
// against stopLocked and supervised restarts.
func (s *Service) launchLocked(env []string, forceKillPort bool) error {
	// An explicit launch supersedes any pending supervised restart.
	s.cancelRestart()

	s.mu.Lock()
	if s.running && s.cmd != nil && s.cmd.Process != nil {
		s.mu.Unlock()
		return nil
	}
	cfg := s.cfg
	s.env = env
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
	command, err := s.resolveCommand(cfg, cfg.Command)
	if err != nil {
		s.setError(err.Error())
		return err
	}
	args := s.expandArgs(cfg, cfg.Args)
	cmd := exec.Command(command, args...)
	cmd.Dir = workdir
	cmd.Env = env
	hideCommandWindow(cmd)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		s.setError(err.Error())
		return err
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		_ = stdout.Close()
		s.setError(err.Error())
		return err
	}
	if err := cmd.Start(); err != nil {
		_ = stdout.Close()
		_ = stderr.Close()
		s.setError(err.Error())
		return err
	}

	myDone := make(chan struct{})
	s.mu.Lock()
	s.gen++
	myGen := s.gen
	s.cmd = cmd
	s.running = true
	s.stopping = false
	s.started = time.Now()
	s.done = myDone
	s.lastErr = ""
	s.mu.Unlock()
	s.addLog("manager", "started: "+command+" "+strings.Join(args, " "))

	go s.pipeLogs("stdout", stdout)
	go s.pipeLogs("stderr", stderr)
	go s.reap(cmd, myGen, myDone)

	if err := s.waitForReady(cfg.Host, cfg.Port, time.Duration(cfg.StartTimeoutSec)*time.Second); err != nil {
		s.setError(err.Error())
		s.stopLocked()
		return err
	}
	s.mu.Lock()
	s.readyOnce = true
	s.mu.Unlock()
	s.addLog("manager", fmt.Sprintf("ready on %s:%d", cfg.Host, cfg.Port))
	return nil
}

// reap waits for one process generation to exit, updates state only if it is
// still the current generation, and hands off to the supervisor for unexpected
// exits. It always closes myDone so a blocked stopLocked can make progress.
func (s *Service) reap(cmd *exec.Cmd, myGen uint64, myDone chan struct{}) {
	waitErr := cmd.Wait()

	s.mu.Lock()
	superseded := s.gen != myGen
	if !superseded {
		s.running = false
		s.cmd = nil
		if waitErr != nil {
			s.lastErr = waitErr.Error()
		}
	}
	stopping := s.stopping
	ranFor := time.Since(s.started)
	readyOnce := s.readyOnce
	autoRestart := !s.cfg.DisableAutoRestart && s.cfg.Enabled
	s.mu.Unlock()

	if superseded {
		// A newer launch already owns the shared state; do not touch it.
		close(myDone)
		return
	}

	if waitErr != nil {
		s.addLog("manager", "exited: "+waitErr.Error())
	} else {
		s.addLog("manager", "exited")
	}
	close(myDone)

	// Only supervise processes that were intentionally left running and had
	// previously reached readiness. Intentional stops, disabled auto-restart,
	// and never-ready processes (usually misconfiguration) are left alone so we
	// never spin in a tight crash loop.
	if stopping || !autoRestart || !readyOnce {
		return
	}
	s.scheduleRestart(ranFor)
}

// scheduleRestart arms a backoff timer to relaunch a crashed process, giving up
// after too many consecutive failures.
func (s *Service) scheduleRestart(ranFor time.Duration) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.stopping {
		return
	}
	if ranFor >= restartStableThreshold {
		s.restartFails = 0
	}
	if s.restartFails >= maxConsecutiveRestartFails {
		s.appendLogLocked("manager", fmt.Sprintf("auto-restart abandoned after %d consecutive failures; start manually to retry", s.restartFails))
		s.lastErr = fmt.Sprintf("crash loop: gave up after %d restarts", s.restartFails)
		return
	}
	delay := restartBackoff(s.restartFails)
	s.restartFails++
	myGen := s.gen
	s.appendLogLocked("manager", fmt.Sprintf("scheduling auto-restart in %s (attempt %d)", delay, s.restartFails))
	s.restartTimer = time.AfterFunc(delay, func() { s.superviseRestart(myGen) })
}

// superviseRestart relaunches the process if it is still the same dead
// generation that scheduled this timer.
func (s *Service) superviseRestart(scheduledGen uint64) {
	s.launchMu.Lock()
	defer s.launchMu.Unlock()

	s.mu.Lock()
	if s.stopping || s.running || s.gen != scheduledGen {
		s.mu.Unlock()
		return
	}
	env := s.env
	s.mu.Unlock()

	s.addLog("manager", "auto-restarting after unexpected exit")
	if err := s.launchLocked(env, false); err != nil {
		s.addLog("manager", "auto-restart failed: "+err.Error())
	}
}

func (s *Service) cancelRestart() {
	s.mu.Lock()
	t := s.restartTimer
	s.restartTimer = nil
	s.mu.Unlock()
	if t != nil {
		t.Stop()
	}
}

func (s *Service) stop() {
	s.launchMu.Lock()
	defer s.launchMu.Unlock()
	s.stopLocked()
}

// stopLocked terminates the running process and blocks until its reaper has
// finished, so callers observe a clean stopped state with the port released.
// The caller must hold launchMu.
func (s *Service) stopLocked() {
	s.cancelRestart()

	s.mu.Lock()
	s.stopping = true
	cmd := s.cmd
	running := s.running
	done := s.done
	cfg := s.cfg
	s.mu.Unlock()

	if !running || cmd == nil || cmd.Process == nil {
		return
	}
	pid := cmd.Process.Pid
	if err := terminateProcess(cmd, pid); err != nil {
		s.addLog("manager", fmt.Sprintf("terminate pid %d failed: %v; forcing kill", pid, err))
		_ = cmd.Process.Kill()
	}
	s.addLog("manager", fmt.Sprintf("stopped pid %d", pid))

	stopTimeout := time.Duration(cfg.StopTimeoutSec) * time.Second
	if done != nil {
		select {
		case <-done:
		case <-time.After(stopTimeout):
			s.addLog("manager", fmt.Sprintf("timed out after %s waiting for pid %d to exit", stopTimeout, pid))
		}
	}
	if err := waitForPortClosed(cfg.Host, cfg.Port, stopTimeout); err != nil {
		s.addLog("manager", err.Error())
	}
}

func (s *Service) snapshot() StatusSnapshot {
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
		URL:       ServiceURL(cfg),
		PID:       pid,
		Uptime:    uptime,
		Command:   cfg.Command + " " + strings.Join(s.expandArgs(cfg, cfg.Args), " "),
		LastError: lastErr,
	}
}

func (s *Service) isRunning() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.running
}

func (s *Service) waitForReady(host string, port int, timeout time.Duration) error {
	if timeout <= 0 {
		timeout = 25 * time.Second
	}
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if portOpen(host, port) {
			return nil
		}
		if !s.isRunning() {
			return fmt.Errorf("%s exited before opening %s:%d", s.name, host, port)
		}
		time.Sleep(200 * time.Millisecond)
	}
	return fmt.Errorf("%s did not open %s:%d within %s", s.name, host, port, timeout)
}

func (s *Service) pipeLogs(stream string, r io.Reader) {
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for scanner.Scan() {
		s.addLog(stream, scanner.Text())
	}
	if err := scanner.Err(); err != nil {
		s.addLog("manager", "log pipe error: "+err.Error())
	}
}

func (s *Service) addLog(source, line string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.appendLogLocked(source, line)
}

// appendLogLocked appends a log entry. The caller must hold s.mu.
func (s *Service) appendLogLocked(source, line string) {
	entry := fmt.Sprintf("%s [%s] %s", time.Now().Format("15:04:05"), source, line)
	s.logs = append(s.logs, entry)
	if len(s.logs) > s.maxLogs {
		s.logs = s.logs[len(s.logs)-s.maxLogs:]
	}
}

func (s *Service) tail() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string{}, s.logs...)
}

func (s *Service) clearLogs() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.logs = nil
}

func (s *Service) setError(value string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.lastErr = value
	s.appendLogLocked("manager", value)
}

// restartBackoff returns the delay before the Nth (0-indexed) supervised
// restart attempt, doubling from the initial value up to the cap.
func restartBackoff(attempt int) time.Duration {
	delay := restartBackoffInitial
	for i := 0; i < attempt; i++ {
		delay *= 2
		if delay >= restartBackoffMax {
			return restartBackoffMax
		}
	}
	return delay
}

func (s *Service) resolvePath(value string) string {
	if value == "" || value == "." {
		return s.root
	}
	if filepath.IsAbs(value) {
		return value
	}
	return filepath.Join(s.root, value)
}

func (s *Service) resolveCommand(cfg ServiceConfig, value string) (string, error) {
	expanded := s.expand(cfg, value)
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

func (s *Service) expandArgs(cfg ServiceConfig, values []string) []string {
	args := make([]string, 0, len(values))
	for _, value := range values {
		args = append(args, s.expand(cfg, value))
	}
	return args
}

func (s *Service) expand(cfg ServiceConfig, value string) string {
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
