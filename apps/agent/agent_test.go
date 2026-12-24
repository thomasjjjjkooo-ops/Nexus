package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestOversizedInventoryPreservesHeartbeatAndCommandResult(t *testing.T) {
	current := report{Models: make([]modelAsset, maxReportedModels)}
	for i := range current.Models {
		current.Models[i] = modelAsset{RootLabel: "权重", RelPath: strings.Repeat("模", 490) + ".gguf", Name: strings.Repeat("型", 240) + ".gguf"}
	}
	previous := &result{ID: "pending", LogText: strings.Repeat("<", 16384)}
	encoded, err := marshalHeartbeat(current, previous)
	if err != nil || len(encoded) > maxHeartbeat {
		t.Fatalf("invalid heartbeat size: %d, %v", len(encoded), err)
	}
	var payload struct {
		Report report
		Result result
	}
	if json.Unmarshal(encoded, &payload) != nil || payload.Result != *previous || len(payload.Report.Models) == 0 || len(payload.Report.Models) >= maxReportedModels || len(current.Models) != maxReportedModels {
		t.Fatal("oversized report lost the result, inventory or changed the cached report")
	}
}

func TestEncryptedStateAndExclusiveWriter(t *testing.T) {
	directory := t.TempDir()
	key := filepath.Join(directory, "key")
	if err := os.WriteFile(key, []byte(base64.StdEncoding.EncodeToString(randomBytes(32))), 0o600); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(directory, "agent")
	first, err := openStore(path, key)
	if err != nil {
		t.Fatal(err)
	}
	defer first.lock.Unlock()
	if second, err := openStore(path, key); err == nil {
		second.lock.Unlock()
		t.Fatal("a second writer opened the identity")
	}
	identity, err := first.open()
	if err != nil {
		t.Fatal(err)
	}
	identity.Pending = &result{ID: "fixture-operation", LogText: "sensitive fixture line"}
	if err := first.save(identity); err != nil {
		t.Fatal(err)
	}
	ciphertext, err := os.ReadFile(first.path)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(ciphertext, identity.Seed) || bytes.Contains(ciphertext, []byte(identity.Pending.LogText)) {
		t.Fatal("the identity file exposes plaintext")
	}
	reopened, err := first.open()
	if err != nil || !bytes.Equal(reopened.Seed, identity.Seed) || reopened.Pending == nil ||
		*reopened.Pending != *identity.Pending {
		t.Fatalf("encrypted identity and pending result did not round-trip: %v", err)
	}
}

type dockerTransport func(*http.Request) (*http.Response, error)

func (transport dockerTransport) RoundTrip(request *http.Request) (*http.Response, error) {
	return transport(request)
}

func TestDockerRefusesUnmanagedAndReadOnlyOperations(t *testing.T) {
	identity := strings.Repeat("a", 64)
	calls := 0
	engine := &dockerEngine{client: &http.Client{Transport: dockerTransport(func(request *http.Request) (*http.Response, error) {
		calls++
		if request.Method != http.MethodGet || !strings.HasSuffix(request.URL.Path, "/"+identity+"/json") {
			t.Fatalf("unexpected Docker request %s %s", request.Method, request.URL.Path)
		}
		response := `{"Id":"` + identity + `","Config":{"Labels":{}}}`
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(response))}, nil
	})}}
	job := command{ID: "fixture", Action: "restart", ContainerID: identity, ExpiresAt: time.Now().Unix() + 30}
	if got := execute(t.Context(), engine, job); got.Error != "docker_denied" || calls != 1 {
		t.Fatalf("unmanaged container was not rejected: %+v, %d requests", got, calls)
	}
	engine.readOnly = true
	if got := execute(t.Context(), engine, job); got.Error != "docker_denied" || calls != 1 {
		t.Fatalf("read-only restriction was not enforced: %+v, %d requests", got, calls)
	}
	for _, action := range []string{"pause", "unpause"} {
		job.Action = action
		if got := execute(t.Context(), engine, job); got.Error != "docker_denied" || calls != 1 {
			t.Fatalf("read-only restriction was not enforced for %s: %+v, %d requests", action, got, calls)
		}
	}
	job.Action = "exec"
	if got := execute(context.Background(), engine, job); got.Error != "docker_denied" || calls != 1 {
		t.Fatalf("unsupported command was not rejected: %+v, %d requests", got, calls)
	}
}

func TestDockerLifecycleQueryParameters(t *testing.T) {
	identity := strings.Repeat("b", 64)
	var posts []string
	engine := &dockerEngine{client: &http.Client{Transport: dockerTransport(func(request *http.Request) (*http.Response, error) {
		if request.Method == http.MethodGet {
			response := `{"Id":"` + identity + `","Config":{"Labels":{"io.nexus.node-managed":"true"}}}`
			return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(response))}, nil
		}
		posts = append(posts, request.URL.RequestURI())
		return &http.Response{StatusCode: http.StatusNoContent, Body: io.NopCloser(strings.NewReader(""))}, nil
	})}}
	for _, action := range []string{"start", "stop", "restart", "pause", "unpause"} {
		job := command{ID: action, Action: action, ContainerID: identity, ExpiresAt: time.Now().Unix() + 30}
		if got := execute(t.Context(), engine, job); got.Error != "" {
			t.Fatalf("%s failed: %+v", action, got)
		}
	}
	want := []string{
		"/v1.48/containers/" + identity + "/start",
		"/v1.48/containers/" + identity + "/stop?t=5",
		"/v1.48/containers/" + identity + "/restart?t=5",
		"/v1.48/containers/" + identity + "/pause",
		"/v1.48/containers/" + identity + "/unpause",
	}
	if len(posts) != len(want) {
		t.Fatalf("expected %d POST requests, got %v", len(want), posts)
	}
	for index := range want {
		if posts[index] != want[index] {
			t.Fatalf("POST %d = %q, want %q", index, posts[index], want[index])
		}
	}
}

func TestDockerIdleCPUAndCgroupMemory(t *testing.T) {
	for fields, want := range map[string]uint64{
		`{"total_inactive_file":30,"inactive_file":10,"cache":60}`: 70,
		`{"inactive_file":0,"cache":60}`:                           100,
		`{"cache":60}`:                                             40,
	} {
		engine := &dockerEngine{client: &http.Client{Transport: dockerTransport(func(request *http.Request) (*http.Response, error) {
			body := `{"cpu_stats":{"cpu_usage":{"total_usage":2},"system_cpu_usage":100},
				"precpu_stats":{"cpu_usage":{"total_usage":2},"system_cpu_usage":50},
				"memory_stats":{"usage":100,"stats":` + fields + `},"pids_stats":{"current":0}}`
			return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body))}, nil
		})}}
		s, err := engine.containerStats(t.Context(), strings.Repeat("a", 64))
		if err != nil || s.MemoryUsed == nil || *s.MemoryUsed != want || s.CPUPercent == nil || *s.CPUPercent != 0 || s.PIDs == nil || *s.PIDs != 0 {
			t.Fatalf("unexpected metrics for %s: %+v, %v", fields, s, err)
		}
	}
}

func TestDockerInventoryCollectsRunningContainerStats(t *testing.T) {
	id := strings.Repeat("c", 64)
	engine := &dockerEngine{client: &http.Client{Transport: dockerTransport(func(request *http.Request) (*http.Response, error) {
		switch {
		case strings.HasPrefix(request.URL.Path, "/v1.48/containers/json"):
			body := `[{"Id":"` + id + `","Names":["/inference"],"Image":"vllm:1","State":"running","Labels":{"io.nexus.node-managed":"true"}}]`
			return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body))}, nil
		case request.URL.Path == "/v1.48/containers/"+id+"/stats":
			body := `{"cpu_stats":{"cpu_usage":{"total_usage":200000000},"system_cpu_usage":1000000000,"online_cpus":4},"precpu_stats":{"cpu_usage":{"total_usage":100000000},"system_cpu_usage":500000000},"memory_stats":{"usage":524288000,"limit":2147483648,"stats":{"inactive_file":24288000}},"networks":{"eth0":{"rx_bytes":1024,"tx_bytes":2048}},"pids_stats":{"current":12}}`
			return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body))}, nil
		default:
			return &http.Response{StatusCode: 404, Body: io.NopCloser(strings.NewReader(""))}, nil
		}
	})}}
	items, err := engine.inventory(t.Context())
	if err != nil {
		t.Fatalf("inventory failed: %v", err)
	}
	if len(items) != 1 || items[0].Stats == nil {
		t.Fatalf("expected 1 container with stats, got %+v", items)
	}
	s := items[0].Stats
	if s.CPUPercent == nil || *s.CPUPercent != 80.0 {
		t.Fatalf("unexpected cpu_percent: %+v", s.CPUPercent)
	}
	if s.MemoryUsed == nil || *s.MemoryUsed != 500000000 || s.MemoryLimit == nil || *s.MemoryLimit != 2147483648 {
		t.Fatalf("unexpected memory stats: %+v", s)
	}
	if s.NetworkRxBytes == nil || *s.NetworkRxBytes != 1024 || s.NetworkTxBytes == nil || *s.NetworkTxBytes != 2048 {
		t.Fatalf("unexpected network stats: %+v", s)
	}
	if s.PIDs == nil || *s.PIDs != 12 {
		t.Fatalf("unexpected pids: %+v", s.PIDs)
	}
}
