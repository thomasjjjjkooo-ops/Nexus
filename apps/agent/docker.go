package main

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"
)

const (
	managedLabel = "io.nexus.node-managed"
	logLimit     = 16 * 1024
	enginePrefix = "http://docker/v1.48"
)

var containerID = regexp.MustCompile("^[a-f0-9]{64}$")

type dockerEngine struct {
	client   *http.Client
	readOnly bool
}

func newDocker(endpoint string, readOnly bool) (*dockerEngine, error) {
	if endpoint == "" {
		return nil, nil
	}
	dial, err := dockerDial(endpoint)
	if err != nil {
		return nil, err
	}
	client := &http.Client{
		Transport: &http.Transport{DialContext: dial, MaxIdleConns: 4, IdleConnTimeout: 30 * time.Second},
		Timeout:   10 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	return &dockerEngine{client, readOnly}, nil
}

type localDialer func(context.Context, string, string) (net.Conn, error)

func (engine *dockerEngine) request(ctx context.Context, method, path string) (*http.Response, error) {
	req, err := http.NewRequestWithContext(ctx, method, enginePrefix+path, nil)
	if err != nil {
		return nil, err
	}
	return engine.client.Do(req)
}

func (engine *dockerEngine) get(ctx context.Context, path string, target any) error {
	res, err := engine.request(ctx, http.MethodGet, path)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return errors.New("Docker did not return the requested container information")
	}
	return json.NewDecoder(io.LimitReader(res.Body, 1024*1024)).Decode(target)
}

func (engine *dockerEngine) inventory(ctx context.Context) ([]container, error) {
	var listing []struct {
		ID     string
		Names  []string
		Image  string
		State  string
		Labels map[string]string
	}
	query := url.Values{"all": {"1"}, "limit": {"100"}, "filters": {`{"label":["io.nexus.node-managed=true"]}`}}
	if err := engine.get(ctx, "/containers/json?"+query.Encode(), &listing); err != nil {
		return nil, err
	}
	summaries := make([]container, 0, min(len(listing), 100))
	for _, item := range listing {
		if !containerID.MatchString(item.ID) || item.Labels[managedLabel] != "true" {
			continue
		}
		name := item.ID[:12]
		if len(item.Names) != 0 {
			name = strings.TrimPrefix(item.Names[0], "/")
		}
		state := item.State
		switch state {
		case "created", "running", "paused", "restarting", "exited", "dead", "removing":
		default:
			state = "unknown"
		}
		image := clip(item.Image, 240)
		if image == "" {
			image = "(unknown)"
		}
		summaries = append(summaries, container{ID: item.ID, Name: clip(name, 128), Image: image, State: state})
		if len(summaries) == 100 {
			break
		}
	}
	engine.attachStats(ctx, summaries)
	return summaries, nil
}

func (engine *dockerEngine) attachStats(ctx context.Context, containers []container) {
	sem := make(chan struct{}, 4)
	var wg sync.WaitGroup
	collected := 0
	for i := range containers {
		if containers[i].State != "running" || collected >= 16 {
			continue
		}
		collected++
		wg.Add(1)
		sem <- struct{}{}
		go func(idx int, id string) {
			defer wg.Done()
			defer func() { <-sem }()
			sctx, cancel := context.WithTimeout(ctx, 2500*time.Millisecond)
			defer cancel()
			if stats, err := engine.containerStats(sctx, id); err == nil {
				containers[idx].Stats = stats
			}
		}(i, containers[i].ID)
	}
	wg.Wait()
}

func (engine *dockerEngine) containerStats(ctx context.Context, id string) (*containerStats, error) {
	var raw struct {
		CPUStats struct {
			CPUUsage struct {
				TotalUsage  uint64   `json:"total_usage"`
				PercpuUsage []uint64 `json:"percpu_usage"`
			} `json:"cpu_usage"`
			SystemCPUUsage uint64 `json:"system_cpu_usage"`
			OnlineCPUs     uint32 `json:"online_cpus"`
		} `json:"cpu_stats"`
		PreCPUStats struct {
			CPUUsage struct {
				TotalUsage uint64 `json:"total_usage"`
			} `json:"cpu_usage"`
			SystemCPUUsage uint64 `json:"system_cpu_usage"`
		} `json:"precpu_stats"`
		MemoryStats struct {
			Usage uint64            `json:"usage"`
			Limit uint64            `json:"limit"`
			Stats map[string]uint64 `json:"stats"`
		} `json:"memory_stats"`
		Networks map[string]struct {
			RxBytes uint64 `json:"rx_bytes"`
			TxBytes uint64 `json:"tx_bytes"`
		} `json:"networks"`
		PidsStats struct {
			Current *uint64 `json:"current"`
		} `json:"pids_stats"`
	}
	if err := engine.get(ctx, "/containers/"+id+"/stats?stream=false", &raw); err != nil {
		return nil, err
	}
	out := &containerStats{}
	if raw.CPUStats.CPUUsage.TotalUsage >= raw.PreCPUStats.CPUUsage.TotalUsage &&
		raw.CPUStats.SystemCPUUsage > raw.PreCPUStats.SystemCPUUsage {
		cpuDelta := float64(raw.CPUStats.CPUUsage.TotalUsage - raw.PreCPUStats.CPUUsage.TotalUsage)
		sysDelta := float64(raw.CPUStats.SystemCPUUsage - raw.PreCPUStats.SystemCPUUsage)
		cpus := float64(raw.CPUStats.OnlineCPUs)
		if cpus == 0 {
			cpus = float64(len(raw.CPUStats.CPUUsage.PercpuUsage))
		}
		if cpus == 0 {
			cpus = 1
		}
		pct := math.Round((cpuDelta/sysDelta)*cpus*10000) / 100
		if pct >= 0 && pct <= 65535 {
			out.CPUPercent = &pct
		}
	}
	if raw.MemoryStats.Limit > 0 || raw.MemoryStats.Usage > 0 {
		used := raw.MemoryStats.Usage
		for _, field := range []string{"total_inactive_file", "inactive_file", "cache"} {
			if cache, ok := raw.MemoryStats.Stats[field]; ok && cache < used {
				used -= cache
				break
			}
		}
		out.MemoryUsed = &used
		if raw.MemoryStats.Limit > 0 {
			limit := raw.MemoryStats.Limit
			out.MemoryLimit = &limit
		}
	}
	if len(raw.Networks) > 0 {
		var rx, tx uint64
		for _, netStats := range raw.Networks {
			rx += netStats.RxBytes
			tx += netStats.TxBytes
		}
		out.NetworkRxBytes = &rx
		out.NetworkTxBytes = &tx
	}
	if pids := raw.PidsStats.Current; pids != nil && *pids <= math.MaxInt32 {
		out.PIDs = pids
	}
	return out, nil
}

func execute(ctx context.Context, engine *dockerEngine, job command) result {
	outcome := result{ID: job.ID}
	if time.Now().Unix() >= job.ExpiresAt {
		outcome.Error = "command_expired"
		return outcome
	}
	if engine == nil || !containerID.MatchString(job.ContainerID) {
		outcome.Error = "docker_denied"
		return outcome
	}
	switch job.Action {
	case "logs":
	case "start", "stop", "restart", "pause", "unpause":
		if engine.readOnly {
			outcome.Error = "docker_denied"
			return outcome
		}
	default:
		outcome.Error = "docker_denied"
		return outcome
	}

	path := "/containers/" + job.ContainerID
	var detail struct {
		ID     string
		Config struct {
			Labels map[string]string
			Tty    bool
		}
	}
	if err := engine.get(ctx, path+"/json", &detail); err != nil {
		outcome.Error = "docker_unavailable"
		return outcome
	}
	if detail.ID != job.ContainerID || detail.Config.Labels[managedLabel] != "true" {
		outcome.Error = "docker_denied"
		return outcome
	}
	if time.Now().Unix() >= job.ExpiresAt {
		outcome.Error = "command_expired"
		return outcome
	}
	if job.Action == "logs" {
		outcome.LogText, outcome.Truncated, outcome.Error = engine.logs(ctx, path, detail.Config.Tty)
		return outcome
	}
	actionPath := path + "/" + job.Action
	if job.Action == "stop" || job.Action == "restart" {
		actionPath += "?t=5"
	}
	response, err := engine.request(ctx, http.MethodPost, actionPath)
	if err != nil {
		outcome.Error = "docker_unavailable"
		return outcome
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusNoContent && response.StatusCode != http.StatusNotModified {
		outcome.Error = "docker_rejected"
	}
	return outcome
}

func (engine *dockerEngine) logs(ctx context.Context, path string, tty bool) (string, bool, string) {
	response, err := engine.request(ctx, http.MethodGet, path+"/logs?stdout=1&stderr=1&timestamps=1&tail=200")
	if err != nil {
		return "", false, "docker_unavailable"
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return "", false, "docker_rejected"
	}
	stream, err := io.ReadAll(io.LimitReader(response.Body, 4*logLimit+1))
	if err != nil {
		return "", false, "docker_unavailable"
	}
	if !tty {
		stream, err = multiplexedLogs(stream)
		if err != nil {
			return "", false, "docker_rejected"
		}
	}
	truncated := len(stream) > logLimit
	return strings.ToValidUTF8(string(stream[:min(len(stream), logLimit)]), "�"), truncated, ""
}

func multiplexedLogs(data []byte) ([]byte, error) {
	var output []byte
	for len(data) >= 8 && len(output) <= logLimit {
		if data[0] != 1 && data[0] != 2 {
			return nil, errors.New("invalid Docker log stream")
		}
		size := binary.BigEndian.Uint32(data[4:8])
		data = data[8:]
		count := int(min(uint32(len(data)), size, uint32(logLimit+1-len(output))))
		output = append(output, data[:count]...)
		if uint32(count) < size {
			break
		}
		data = data[count:]
	}
	return output, nil
}
