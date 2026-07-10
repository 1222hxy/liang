package manager

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"github.com/pelletier/go-toml/v2"
)

const DefaultLogLines = 500

type Config struct {
	Workbench WorkbenchConfig `toml:"workbench" json:"workbench"`
	Backend   ServiceConfig   `toml:"backend" json:"backend"`
	Collector ServiceConfig   `toml:"collector" json:"collector"`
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
	DisableAutoRestart bool     `toml:"disable_auto_restart" json:"disableAutoRestart"`
	StartTimeoutSec    int      `toml:"start_timeout_seconds" json:"startTimeoutSeconds"`
	StopTimeoutSec     int      `toml:"stop_timeout_seconds" json:"stopTimeoutSeconds"`
	Workdir            string   `toml:"workdir" json:"workdir"`
	Command            string   `toml:"command" json:"command"`
	Args               []string `toml:"args" json:"args"`
}

type LogConfig struct {
	MaxLines int `toml:"max_lines" json:"maxLines"`
}

func LoadConfig(path string) (Config, error) {
	if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		cfg := DefaultConfig()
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
	NormalizeConfig(&cfg)
	return cfg, nil
}

func MarshalConfig(cfg Config) ([]byte, error) {
	return toml.Marshal(cfg)
}

func UnmarshalConfig(data []byte) (Config, error) {
	var cfg Config
	if err := toml.Unmarshal(data, &cfg); err != nil {
		return Config{}, fmt.Errorf("invalid TOML: %w", err)
	}
	NormalizeConfig(&cfg)
	return cfg, nil
}

func DefaultConfig() Config {
	cfg := defaultConfigNoNormalize()
	NormalizeConfig(&cfg)
	return cfg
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
			Args:               []string{"-m", "uvicorn", "liang.api:app", "--host", "{host}", "--port", "{port}"},
		},
		Collector: ServiceConfig{
			Enabled:            true,
			Host:               "127.0.0.1",
			Port:               8010,
			KillOnPortConflict: false,
			StartTimeoutSec:    25,
			StopTimeoutSec:     10,
			Workdir:            ".",
			Command:            `.\.venv\Scripts\python.exe`,
			Args:               []string{"-m", "liang.marketdata.l1.daemon", "--host", "{host}", "--port", "{port}", "--output-root", "data/l1", "--symbols", "BTCUSDT"},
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
		Logs: LogConfig{MaxLines: DefaultLogLines},
	}
}

func NormalizeConfig(cfg *Config) {
	defaults := defaultConfigNoNormalize()
	if cfg.Workbench.Name == "" {
		cfg.Workbench.Name = defaults.Workbench.Name
	}
	normalizeService(&cfg.Backend, defaults.Backend)
	normalizeService(&cfg.Collector, defaults.Collector)
	normalizeService(&cfg.Frontend, defaults.Frontend)
	if cfg.Logs.MaxLines <= 0 {
		cfg.Logs.MaxLines = defaults.Logs.MaxLines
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

func ProjectRoot() (string, error) {
	wd, err := os.Getwd()
	if err != nil {
		return "", err
	}
	for {
		if exists(filepath.Join(wd, "liang")) && exists(filepath.Join(wd, "frontend")) {
			return wd, nil
		}
		parent := filepath.Dir(wd)
		if parent == wd {
			return "", errors.New("could not find project root with liang and frontend directories")
		}
		wd = parent
	}
}

func exists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

func ServiceURL(cfg ServiceConfig) string {
	host := cfg.Host
	if host == "" {
		host = "127.0.0.1"
	}
	return fmt.Sprintf("http://%s:%d", host, cfg.Port)
}
