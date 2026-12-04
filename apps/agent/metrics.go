package main

import (
	"context"
	"net"
	"os"
	"runtime"
	"slices"
	"strings"

	"github.com/shirou/gopsutil/v4/cpu"
	"github.com/shirou/gopsutil/v4/disk"
	"github.com/shirou/gopsutil/v4/mem"
)

func clip(input string, limit int) string {
	input = strings.TrimSpace(input)
	runes := []rune(input)
	if len(runes) > limit {
		return string(runes[:limit])
	}
	return input
}

func addresses() []string {
	result := make([]string, 0, 16)
	addresses, _ := net.InterfaceAddrs()
	for _, address := range addresses {
		ip, _, err := net.ParseCIDR(address.String())
		if err == nil && ip.IsGlobalUnicast() && !slices.Contains(result, ip.String()) {
			result = append(result, ip.String())
		}
		if len(result) == 16 {
			break
		}
	}
	return result
}

func collect(ctx context.Context, scope, diskPath string, engine *dockerEngine) report {
	host, _ := os.Hostname()
	if host == "" {
		host = "unknown"
	}
	metrics := resources{CPUCount: runtime.NumCPU()}
	if percent, err := cpu.PercentWithContext(ctx, 0, false); err == nil && len(percent) == 1 &&
		percent[0] >= 0 && percent[0] <= 100 {
		metrics.CPUPercent = &percent[0]
	}
	if memory, err := mem.VirtualMemoryWithContext(ctx); err == nil {
		metrics.MemoryTotal, metrics.MemoryUsed, metrics.MemoryAvailable = &memory.Total, &memory.Used, &memory.Available
	}
	if usage, err := disk.UsageWithContext(ctx, diskPath); err == nil {
		metrics.DiskTotal, metrics.DiskUsed = &usage.Total, &usage.Used
	}
	current := report{
		Hostname: clip(host, 100), OS: runtime.GOOS, Arch: runtime.GOARCH, Version: version,
		Scope: scope, Addresses: addresses(), Resources: metrics,
		Capabilities: []string{}, Containers: []container{},
	}
	if engine != nil {
		if instances, err := engine.inventory(ctx); err == nil {
			current.Containers = instances
			current.Capabilities = append(current.Capabilities, "inventory", "logs")
			if !engine.readOnly {
				current.Capabilities = append(current.Capabilities, "lifecycle")
			}
		}
	}
	return current
}
