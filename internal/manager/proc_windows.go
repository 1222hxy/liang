package manager

import (
	"os/exec"
	"strconv"
	"syscall"
)

const createNoWindow = 0x08000000

func hideCommandWindow(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: createNoWindow,
	}
}

func runHelper(name string, args ...string) error {
	cmd := exec.Command(name, args...)
	hideCommandWindow(cmd)
	return cmd.Run()
}

// terminateProcess kills the whole process tree on Windows so that child
// processes spawned by npm/uvicorn (e.g. node, python workers) are not orphaned.
func terminateProcess(cmd *exec.Cmd, pid int) error {
	return runHelper("taskkill", "/PID", strconv.Itoa(pid), "/T", "/F")
}
