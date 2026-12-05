package main

import (
	"context"
	"encoding/csv"
	"encoding/json"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"
)

type gpuProcess struct {
	PID       int      `json:"pid"`
	Name      string   `json:"name"`
	MemoryMiB *float64 `json:"memory_mib"`
}

type gpuDevice struct {
	ID          string       `json:"id"`
	Name        string       `json:"name"`
	Backend     string       `json:"backend"`
	MemoryKind  string       `json:"memory_kind"`
	TotalMiB    *float64     `json:"total_mib"`
	UsedMiB     *float64     `json:"used_mib"`
	FreeMiB     *float64     `json:"free_mib"`
	Utilization *float64     `json:"utilization"`
	Temperature *float64     `json:"temperature_c"`
	PowerWatts  *float64     `json:"power_watts"`
	Cores       *int         `json:"cores"`
	SampledAt   int64        `json:"sampled_at"`
	Processes   []gpuProcess `json:"processes"`
}

type gpuProbe struct {
	checked time.Time
	devices []gpuDevice
}

func (probe *gpuProbe) sample(ctx context.Context, scope string) []gpuDevice {
	now := time.Now()
	if now.Sub(probe.checked) < 10*time.Second {
		return probe.devices
	}
	probe.checked = now
	probe.devices = []gpuDevice{}
	if runtime.GOOS == "darwin" && scope == "host" {
		data, err := exec.CommandContext(ctx, "/usr/sbin/system_profiler", "SPDisplaysDataType", "-json").Output()
		if err == nil {
			probe.devices = appleGPU(data, now.Unix())
		}
	} else if runtime.GOOS == "linux" || runtime.GOOS == "windows" {
		devices := nvidiaGPU(ctx, now.Unix())
		if len(devices) < 16 {
			devices = append(devices, rocmGPU(ctx, now.Unix())...)
		}
		if len(devices) < 16 {
			devices = append(devices, intelGPU(ctx, now.Unix())...)
		}
		if len(devices) > 16 {
			devices = devices[:16]
		}
		probe.devices = devices
	}
	return probe.devices
}

func appleGPU(data []byte, at int64) []gpuDevice {
	var inventory struct {
		Displays []struct {
			Name   string `json:"_name"`
			Model  string `json:"spdisplays_model"`
			Vendor string `json:"spdisplays_vendor"`
			Cores  string `json:"sppci_cores"`
		} `json:"SPDisplaysDataType"`
	}
	devices := []gpuDevice{}
	if json.Unmarshal(data, &inventory) != nil {
		return devices
	}
	for _, board := range inventory.Displays {
		name := clip(board.Model, 100)
		if name == "" {
			name = clip(board.Name, 100)
		}
		if board.Vendor != "sppci_vendor_Apple" || name == "" || len(devices) == 16 {
			continue
		}
		device := gpuDevice{
			ID: "apple-metal-" + strconv.Itoa(len(devices)), Name: name,
			Backend: "metal", MemoryKind: "unified", SampledAt: at, Processes: nil,
		}
		if cores, err := strconv.Atoi(board.Cores); err == nil && cores > 0 && cores <= 65535 {
			device.Cores = &cores
		}
		devices = append(devices, device)
	}
	return devices
}

func nvidiaGPU(ctx context.Context, at int64) []gpuDevice {
	path, err := exec.LookPath("nvidia-smi")
	if err != nil || !filepath.IsAbs(path) {
		return []gpuDevice{}
	}
	query := exec.CommandContext(ctx, path,
		"--query-gpu=uuid,name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw,mig.mode.current",
		"--format=csv,noheader,nounits",
	)
	data, err := query.Output()
	if err != nil {
		return []gpuDevice{}
	}
	gpus := nvidiaDevices(string(data), at)
	processes, err := exec.CommandContext(ctx, path,
		"--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory",
		"--format=csv,noheader,nounits",
	).Output()
	if err == nil {
		rows := gpuRows(string(processes), 4)
		for index := range gpus {
			gpus[index].Processes = nvidiaProcesses(rows, gpus[index].ID)
		}
	}
	return gpus
}

func gpuRows(data string, fields int) [][]string {
	reader := csv.NewReader(strings.NewReader(data))
	reader.FieldsPerRecord = fields
	reader.TrimLeadingSpace = true
	rows, _ := reader.ReadAll()
	return rows
}

func gpuMetric(text string, maximum float64) *float64 {
	value, err := strconv.ParseFloat(strings.TrimSpace(text), 64)
	if err == nil && value >= 0 && value <= maximum {
		return &value
	}
	return nil
}

func nvidiaDevices(data string, at int64) []gpuDevice {
	devices := []gpuDevice{}
	for _, row := range gpuRows(data, 9) {
		id, name := strings.TrimSpace(row[0]), clip(row[1], 100)
		if !strings.HasPrefix(id, "GPU-") || len(id) > 100 || name == "" || len(devices) == 16 {
			continue
		}
		device := gpuDevice{
			ID: id, Name: name, Backend: "cuda", MemoryKind: "dedicated", SampledAt: at,
			TotalMiB: gpuMetric(row[2], 1<<30), UsedMiB: gpuMetric(row[3], 1<<30),
			FreeMiB: gpuMetric(row[4], 1<<30), Utilization: gpuMetric(row[5], 100),
			Temperature: gpuMetric(row[6], 250), PowerWatts: gpuMetric(row[7], 10000),
		}
		if strings.TrimSpace(row[8]) == "Enabled" {
			// The parent device's memory cannot authorize a MIG partition.
			device.FreeMiB = nil
		}
		devices = append(devices, device)
	}
	return devices
}

func nvidiaProcesses(rows [][]string, identity string) []gpuProcess {
	processes := []gpuProcess{}
	for _, row := range rows {
		if strings.TrimSpace(row[0]) != identity || len(processes) == 24 {
			continue
		}
		pid, err := strconv.Atoi(strings.TrimSpace(row[1]))
		name := clip(row[2], 120)
		if err == nil && pid > 0 && name != "" {
			processes = append(processes, gpuProcess{pid, name, gpuMetric(row[3], 1<<30)})
		}
	}
	return processes
}

func rocmGPU(ctx context.Context, at int64) []gpuDevice {
	path, err := exec.LookPath("rocm-smi")
	if err != nil || !filepath.IsAbs(path) {
		return []gpuDevice{}
	}
	data, err := exec.CommandContext(ctx, path,
		"--showproductname", "--showuse", "--showmeminfo", "vram",
		"--showtemp", "--showpower", "--json",
	).Output()
	if err != nil {
		return []gpuDevice{}
	}
	return rocmDevices(data, at)
}

func rocmDevices(data []byte, at int64) []gpuDevice {
	var cards map[string]map[string]any
	if json.Unmarshal(data, &cards) != nil {
		return []gpuDevice{}
	}
	keys := make([]string, 0, len(cards))
	for key := range cards {
		if strings.HasPrefix(key, "card") {
			keys = append(keys, key)
		}
	}
	// Deterministic ordering
	for i := 0; i < len(keys); i++ {
		for j := i + 1; j < len(keys); j++ {
			if keys[j] < keys[i] {
				keys[i], keys[j] = keys[j], keys[i]
			}
		}
	}
	devices := []gpuDevice{}
	for _, card := range keys {
		if len(devices) == 16 {
			break
		}
		fields := cards[card]
		name := clip(firstString(fields, "Card Series", "Card Model", "Card series", "Product Name"), 100)
		if name == "" {
			name = "AMD ROCm GPU (" + card + ")"
		}
		id := "rocm-" + strings.Map(func(r rune) rune {
			if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '_' || r == '-' || r == '.' {
				return r
			}
			return '-'
		}, card)
		totalB := firstFloat(fields, "VRAM Total Memory (B)", "VRAM Total Memory (Bytes)")
		usedB := firstFloat(fields, "VRAM Total Used Memory (B)", "VRAM Used Memory (B)")
		var totalMiB, usedMiB, freeMiB *float64
		if totalB != nil && *totalB > 0 {
			val := *totalB / (1024 * 1024)
			totalMiB = &val
		}
		if usedB != nil && *usedB >= 0 {
			val := *usedB / (1024 * 1024)
			usedMiB = &val
		}
		if totalMiB != nil && usedMiB != nil && *totalMiB >= *usedMiB {
			val := *totalMiB - *usedMiB
			freeMiB = &val
		}
		util := boundedPtr(firstFloat(fields, "GPU use (%)", "GPU Activity (%)"), 100)
		temp := boundedPtr(firstFloat(fields, "Temperature (Sensor edge) (C)", "Temperature (Sensor junction) (C)", "Temperature (C)"), 250)
		power := boundedPtr(firstFloat(fields, "Average Graphics Package Power (W)", "Current Socket Graphics Package Power (W)", "Power (W)"), 10000)
		devices = append(devices, gpuDevice{
			ID: clip(id, 100), Name: name, Backend: "rocm", MemoryKind: "dedicated",
			TotalMiB: totalMiB, UsedMiB: usedMiB, FreeMiB: freeMiB,
			Utilization: util, Temperature: temp, PowerWatts: power,
			SampledAt: at, Processes: nil,
		})
	}
	return devices
}

func intelGPU(ctx context.Context, at int64) []gpuDevice {
	path, err := exec.LookPath("xpu-smi")
	if err != nil || !filepath.IsAbs(path) {
		return []gpuDevice{}
	}
	data, err := exec.CommandContext(ctx, path, "discovery", "-j").Output()
	if err != nil {
		return []gpuDevice{}
	}
	return intelDevices(data, at)
}

func intelDevices(data []byte, at int64) []gpuDevice {
	var parsed struct {
		Devices []struct {
			DeviceID        int      `json:"device_id"`
			DeviceName      string   `json:"device_name"`
			MemoryBytes     float64  `json:"memory_physical_size_byte"`
			MemoryUsedBytes float64  `json:"memory_used_byte"`
			Utilization     *float64 `json:"gpu_utilization"`
			Temperature     *float64 `json:"gpu_temperature"`
			PowerWatts      *float64 `json:"gpu_power"`
		} `json:"device_list"`
	}
	if json.Unmarshal(data, &parsed) != nil {
		return []gpuDevice{}
	}
	devices := []gpuDevice{}
	for _, item := range parsed.Devices {
		if len(devices) == 16 {
			break
		}
		name := clip(item.DeviceName, 100)
		if name == "" {
			continue
		}
		var totalMiB, usedMiB, freeMiB *float64
		if item.MemoryBytes > 0 {
			val := item.MemoryBytes / (1024 * 1024)
			totalMiB = &val
		}
		if item.MemoryUsedBytes > 0 {
			val := item.MemoryUsedBytes / (1024 * 1024)
			usedMiB = &val
			if totalMiB != nil && *totalMiB >= val {
				rem := *totalMiB - val
				freeMiB = &rem
			}
		}
		devices = append(devices, gpuDevice{
			ID:          "intel-xpu-" + strconv.Itoa(item.DeviceID),
			Name:        name,
			Backend:     "intel",
			MemoryKind:  "dedicated",
			TotalMiB:    totalMiB,
			UsedMiB:     usedMiB,
			FreeMiB:     freeMiB,
			Utilization: boundedPtr(item.Utilization, 100),
			Temperature: boundedPtr(item.Temperature, 250),
			PowerWatts:  boundedPtr(item.PowerWatts, 10000),
			SampledAt:   at,
			Processes:   nil,
		})
	}
	return devices
}

func firstString(fields map[string]any, keys ...string) string {
	for _, key := range keys {
		if raw, ok := fields[key]; ok {
			if s, ok := raw.(string); ok && strings.TrimSpace(s) != "" {
				return strings.TrimSpace(s)
			}
		}
	}
	return ""
}

func firstFloat(fields map[string]any, keys ...string) *float64 {
	for _, key := range keys {
		raw, ok := fields[key]
		if !ok || raw == nil {
			continue
		}
		switch v := raw.(type) {
		case float64:
			if v >= 0 {
				val := v
				return &val
			}
		case string:
			cleaned := strings.TrimSpace(strings.TrimSuffix(strings.TrimSpace(v), "%"))
			if parsed, err := strconv.ParseFloat(cleaned, 64); err == nil && parsed >= 0 {
				return &parsed
			}
		}
	}
	return nil
}

func boundedPtr(v *float64, maximum float64) *float64 {
	if v == nil || *v < 0 || *v > maximum {
		return nil
	}
	val := *v
	return &val
}
