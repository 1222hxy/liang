package manager

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
)

const (
	BackendServiceName   = "backend"
	CollectorServiceName = "collector"
	FrontendServiceName  = "frontend"
)

// AppStatus is the aggregate status surfaced to any UI.
type AppStatus struct {
	ProjectRoot  string           `json:"projectRoot"`
	ConfigPath   string           `json:"configPath"`
	BackendURL   string           `json:"backendUrl"`
	CollectorURL string           `json:"collectorUrl"`
	FrontendURL  string           `json:"frontendUrl"`
	Services     []StatusSnapshot `json:"services"`
}

// Manager owns configuration and the managed services. It is UI-agnostic: any
// front-end (Wails GUI, terminal TUI) drives it through these methods and
// observes changes via OnStatusChange.
type Manager struct {
	root       string
	configPath string

	// OnStatusChange, if set, is invoked after any state transition so a UI can
	// refresh. It must be safe to call from arbitrary goroutines.
	OnStatusChange func()

	configMu sync.RWMutex
	config   Config

	servicesMu sync.Mutex
	services   map[string]*Service
}

// New builds a Manager rooted at the project directory, loading (or creating)
// config.toml.
func New() (*Manager, error) {
	root, err := ProjectRoot()
	if err != nil {
		return nil, err
	}
	configPath := filepath.Join(root, "config.toml")
	cfg, err := LoadConfig(configPath)
	if err != nil {
		return nil, err
	}
	m := &Manager{
		root:       root,
		configPath: configPath,
		config:     cfg,
	}
	m.rebuildServices()
	return m, nil
}

func (m *Manager) Root() string       { return m.root }
func (m *Manager) ConfigPath() string { return m.configPath }

func (m *Manager) Config() Config {
	m.configMu.RLock()
	defer m.configMu.RUnlock()
	return m.config
}

func (m *Manager) ConfigText() (string, error) {
	data, err := os.ReadFile(m.configPath)
	if err != nil {
		return "", err
	}
	return string(data), nil
}

func (m *Manager) SaveConfigText(value string) error {
	cfg, err := UnmarshalConfig([]byte(value))
	if err != nil {
		return err
	}
	data, err := MarshalConfig(cfg)
	if err != nil {
		return err
	}
	if err := os.WriteFile(m.configPath, data, 0o644); err != nil {
		return err
	}
	m.configMu.Lock()
	m.config = cfg
	m.configMu.Unlock()
	m.rebuildServices()
	m.notify()
	return nil
}

func (m *Manager) Status() AppStatus {
	m.configMu.RLock()
	backend := m.config.Backend
	collector := m.config.Collector
	frontend := m.config.Frontend
	m.configMu.RUnlock()

	return AppStatus{
		ProjectRoot:  m.root,
		ConfigPath:   m.configPath,
		BackendURL:   ServiceURL(backend),
		CollectorURL: ServiceURL(collector),
		FrontendURL:  ServiceURL(frontend),
		Services: []StatusSnapshot{
			m.mustService(BackendServiceName).snapshot(),
			m.mustService(CollectorServiceName).snapshot(),
			m.mustService(FrontendServiceName).snapshot(),
		},
	}
}

func (m *Manager) StartAll() error {
	var errs []string
	for _, name := range []string{BackendServiceName, CollectorServiceName, FrontendServiceName} {
		if err := m.StartService(name); err != nil {
			errs = append(errs, fmt.Sprintf("%s: %v", name, err))
		}
	}
	return joinErrs(errs)
}

func (m *Manager) StopAll() error {
	for _, name := range []string{FrontendServiceName, CollectorServiceName, BackendServiceName} {
		if svc := m.service(name); svc != nil {
			svc.stop()
		}
	}
	m.notify()
	return nil
}

func (m *Manager) RestartAll() error {
	_ = m.StopAll()
	return m.StartAll()
}

func (m *Manager) ForceRestartAll() error {
	_ = m.StopAll()
	var errs []string
	for _, name := range []string{BackendServiceName, CollectorServiceName, FrontendServiceName} {
		if err := m.ForceStartService(name); err != nil {
			errs = append(errs, fmt.Sprintf("%s: %v", name, err))
		}
	}
	return joinErrs(errs)
}

func (m *Manager) StartService(name string) error {
	svc, err := m.serviceOrErr(name)
	if err != nil {
		return err
	}
	err = svc.start(m.envFor(name), false)
	m.notify()
	return err
}

func (m *Manager) ForceStartService(name string) error {
	svc, err := m.serviceOrErr(name)
	if err != nil {
		return err
	}
	err = svc.start(m.envFor(name), true)
	m.notify()
	return err
}

func (m *Manager) StopService(name string) error {
	svc, err := m.serviceOrErr(name)
	if err != nil {
		return err
	}
	svc.stop()
	m.notify()
	return nil
}

func (m *Manager) RestartService(name string) error {
	if err := m.StopService(name); err != nil {
		return err
	}
	return m.StartService(name)
}

func (m *Manager) ForceRestartService(name string) error {
	if err := m.StopService(name); err != nil {
		return err
	}
	return m.ForceStartService(name)
}

func (m *Manager) Logs(name string) ([]string, error) {
	svc, err := m.serviceOrErr(name)
	if err != nil {
		return nil, err
	}
	return svc.tail(), nil
}

func (m *Manager) ClearLogs(name string) {
	if svc := m.service(name); svc != nil {
		svc.clearLogs()
	}
}

func (m *Manager) AutoStart() bool {
	m.configMu.RLock()
	defer m.configMu.RUnlock()
	return m.config.Workbench.AutoStart
}

func (m *Manager) service(name string) *Service {
	m.servicesMu.Lock()
	defer m.servicesMu.Unlock()
	return m.services[name]
}

func (m *Manager) mustService(name string) *Service {
	if svc := m.service(name); svc != nil {
		return svc
	}
	// Only reached for the two well-known names, which rebuildServices always
	// creates; return an empty placeholder to avoid a nil-deref in Status.
	return newService(name, m.root, ServiceConfig{}, DefaultLogLines)
}

func (m *Manager) serviceOrErr(name string) (*Service, error) {
	if svc := m.service(name); svc != nil {
		return svc, nil
	}
	return nil, fmt.Errorf("unknown service: %s", name)
}

func (m *Manager) rebuildServices() {
	m.configMu.RLock()
	cfg := m.config
	m.configMu.RUnlock()
	maxLogs := cfg.Logs.MaxLines
	if maxLogs <= 0 {
		maxLogs = DefaultLogLines
	}

	m.servicesMu.Lock()
	defer m.servicesMu.Unlock()
	if m.services == nil {
		m.services = map[string]*Service{
			BackendServiceName:   newService(BackendServiceName, m.root, cfg.Backend, maxLogs),
			CollectorServiceName: newService(CollectorServiceName, m.root, cfg.Collector, maxLogs),
			FrontendServiceName:  newService(FrontendServiceName, m.root, cfg.Frontend, maxLogs),
		}
		return
	}
	if svc := m.services[BackendServiceName]; svc != nil {
		svc.updateConfig(cfg.Backend, maxLogs)
	} else {
		m.services[BackendServiceName] = newService(BackendServiceName, m.root, cfg.Backend, maxLogs)
	}
	if svc := m.services[CollectorServiceName]; svc != nil {
		svc.updateConfig(cfg.Collector, maxLogs)
	} else {
		m.services[CollectorServiceName] = newService(CollectorServiceName, m.root, cfg.Collector, maxLogs)
	}
	if svc := m.services[FrontendServiceName]; svc != nil {
		svc.updateConfig(cfg.Frontend, maxLogs)
	} else {
		m.services[FrontendServiceName] = newService(FrontendServiceName, m.root, cfg.Frontend, maxLogs)
	}
}

func (m *Manager) envFor(name string) []string {
	m.configMu.RLock()
	cfg := m.config
	m.configMu.RUnlock()
	env := os.Environ()
	backendURL := ServiceURL(cfg.Backend)
	env = append(env,
		"LIANG_BACKEND_URL="+backendURL,
		"LIANG_BACKEND_HOST="+cfg.Backend.Host,
		"LIANG_BACKEND_PORT="+strconv.Itoa(cfg.Backend.Port),
		"LIANG_COLLECTOR_URL="+ServiceURL(cfg.Collector),
		"LIANG_COLLECTOR_HOST="+cfg.Collector.Host,
		"LIANG_COLLECTOR_PORT="+strconv.Itoa(cfg.Collector.Port),
		"LIANG_FRONTEND_HOST="+cfg.Frontend.Host,
		"LIANG_FRONTEND_PORT="+strconv.Itoa(cfg.Frontend.Port),
	)
	return env
}

func (m *Manager) notify() {
	if m.OnStatusChange != nil {
		m.OnStatusChange()
	}
}

func joinErrs(errs []string) error {
	if len(errs) > 0 {
		return errors.New(strings.Join(errs, "; "))
	}
	return nil
}
