package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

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
