package main

import (
	"runtime/debug"
	"time"
)

const (
	memLimit           = 128 << 20 // 128 MiB; the TUI holds far less than the GUI
	memReclaimInterval = 2 * time.Minute
)

// startMemoryReclaimer bounds the Go heap and periodically returns freed memory
// to the OS so the process's resident size tracks actual usage.
func startMemoryReclaimer() {
	debug.SetMemoryLimit(memLimit)
	go func() {
		ticker := time.NewTicker(memReclaimInterval)
		defer ticker.Stop()
		for range ticker.C {
			debug.FreeOSMemory()
		}
	}()
}
