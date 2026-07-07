package manager

import (
	"errors"
	"fmt"
	"net"
	"os"
	"os/exec"
	"runtime"
	"strconv"
	"strings"
	"time"
)

type PortOwner struct {
	Open bool
	PID  int
}

func portOpen(host string, port int) bool {
	return portOwner(host, port).Open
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
