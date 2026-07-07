package main

import (
	"context"
	"runtime/debug"
	"time"
)

const (
	// memLimit caps the Go heap so the runtime reclaims aggressively instead of
	// letting resident memory drift upward. This bounds the Go layer only; the
	// WebView2 host process and the managed node/python children are separate.
	memLimit = 256 << 20 // 256 MiB

	memReclaimInterval = 2 * time.Minute
)

// startMemoryReclaimer sets a soft heap limit and periodically returns freed
// memory to the OS so the process's resident size stays close to what it
// actually uses. It stops when ctx is cancelled (app shutdown).
func startMemoryReclaimer(ctx context.Context) {
	debug.SetMemoryLimit(memLimit)
	go func() {
		ticker := time.NewTicker(memReclaimInterval)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				debug.FreeOSMemory()
			}
		}
	}()
}
