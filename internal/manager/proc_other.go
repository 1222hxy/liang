//go:build !windows

package manager

import "os/exec"

func hideCommandWindow(cmd *exec.Cmd) {}

func runHelper(name string, args ...string) error {
	return exec.Command(name, args...).Run()
}

func terminateProcess(cmd *exec.Cmd, pid int) error {
	return cmd.Process.Kill()
}
