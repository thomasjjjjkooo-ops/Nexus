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
		probe.devices = nvidiaGPU(ctx, now.Unix())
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
