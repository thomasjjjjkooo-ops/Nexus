package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

const (
	gatewayPath  = "/agent/v1"
	maxResponse  = 64 * 1024
	maxHeartbeat = 512 * 1024
	version      = "1.1.0"
)

type resources struct {
	CPUCount        int      `json:"cpu_count"`
	CPUPercent      *float64 `json:"cpu_percent"`
	MemoryTotal     *uint64  `json:"memory_total"`
	MemoryUsed      *uint64  `json:"memory_used"`
	MemoryAvailable *uint64  `json:"memory_available"`
	DiskTotal       *uint64  `json:"disk_total"`
	DiskUsed        *uint64  `json:"disk_used"`
}

type containerStats struct {
	CPUPercent     *float64 `json:"cpu_percent,omitempty"`
	MemoryUsed     *uint64  `json:"memory_used,omitempty"`
	MemoryLimit    *uint64  `json:"memory_limit,omitempty"`
	NetworkRxBytes *uint64  `json:"network_rx_bytes,omitempty"`
	NetworkTxBytes *uint64  `json:"network_tx_bytes,omitempty"`
	PIDs           *uint64  `json:"pids,omitempty"`
}

type container struct {
	ID    string          `json:"id"`
	Name  string          `json:"name"`
	Image string          `json:"image"`
	State string          `json:"state"`
	Stats *containerStats `json:"stats,omitempty"`
}

type report struct {
	Hostname     string       `json:"hostname"`
	OS           string       `json:"os"`
	Arch         string       `json:"arch"`
	Version      string       `json:"version"`
	Scope        string       `json:"scope"`
	Addresses    []string     `json:"addresses"`
	Resources    resources    `json:"resources"`
	Capabilities []string     `json:"capabilities"`
	Containers   []container  `json:"containers"`
	GPUs         []gpuDevice  `json:"gpus"`
	Models       []modelAsset `json:"models,omitempty"`
}

type command struct {
	ID          string `json:"id"`
	ContainerID string `json:"container_id"`
	Action      string `json:"action"`
	ExpiresAt   int64  `json:"expires_at"`
}

type result struct {
	ID        string `json:"id"`
	Error     string `json:"error,omitempty"`
	LogText   string `json:"log_text,omitempty"`
	Truncated bool   `json:"truncated"`
}

type reply struct {
	Acknowledged string   `json:"acknowledged"`
	Command      *command `json:"command"`
}

type gateway struct {
	origin string
	client *http.Client
	key    ed25519.PrivateKey
	public string
	nodeID string
}

type gatewayStatus int

func (status gatewayStatus) Error() string {
	return fmt.Sprintf("gateway returned HTTP %d", status)
}

func base64url(data []byte) string {
	return base64.RawURLEncoding.EncodeToString(data)
}

func shaHex(data []byte) string {
	digest := sha256.Sum256(data)
	return hex.EncodeToString(digest[:])
}

func newGateway(origin, caPath string, key ed25519.PrivateKey) (*gateway, error) {
	address, err := url.Parse(origin)
	if err != nil || address.Scheme != "https" || address.Hostname() == "" ||
		address.User != nil || address.ForceQuery || address.RawQuery != "" || address.Fragment != "" ||
		(address.Path != "" && address.Path != "/") {
		return nil, errors.New("server must be an HTTPS origin")
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.TLSClientConfig = &tls.Config{MinVersion: tls.VersionTLS12}
	if caPath != "" {
		certificates, err := os.ReadFile(caPath)
		if err != nil {
			return nil, fmt.Errorf("read gateway CA: %w", err)
		}
		pool := x509.NewCertPool()
		if !pool.AppendCertsFromPEM(certificates) {
			return nil, errors.New("gateway CA file contains no PEM certificates")
		}
		transport.TLSClientConfig.RootCAs = pool
	}
	client := &http.Client{
		Transport: transport,
		Timeout:   12 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	public := key.Public().(ed25519.PublicKey)
	return &gateway{
		origin: strings.TrimRight(origin, "/"), client: client,
		key: key, public: base64url(public), nodeID: shaHex(public),
	}, nil
}

func (gateway *gateway) post(ctx context.Context, path string, data []byte, signed bool, target any) error {
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, gateway.origin+path, bytes.NewReader(data))
	if err != nil {
		return err
	}
	request.Header.Set("Content-Type", "application/json")
	if signed {
		nonce := base64url(randomBytes(16))
		stamp := fmt.Sprint(time.Now().Unix())
		message := strings.Join([]string{
			"NEXUS-AGENT-1", "POST", path, gateway.nodeID, stamp, nonce, shaHex(data),
		}, "\n")
		request.Header.Set("X-Nexus-Node", gateway.nodeID)
		request.Header.Set("X-Nexus-Timestamp", stamp)
		request.Header.Set("X-Nexus-Nonce", nonce)
		request.Header.Set("X-Nexus-Signature", base64url(ed25519.Sign(gateway.key, []byte(message))))
	}
	response, err := gateway.client.Do(request)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if target == nil && response.StatusCode == http.StatusNoContent {
		return nil
	}
	if response.StatusCode != http.StatusOK || target == nil {
		return gatewayStatus(response.StatusCode)
	}
	return json.NewDecoder(io.LimitReader(response.Body, maxResponse)).Decode(target)
}

func (gateway *gateway) enroll(ctx context.Context, token string) error {
	message := "NEXUS-ENROLL-1\n" + token + "\n" + gateway.public
	payload := map[string]string{
		"invitation": token, "public_key": gateway.public,
		"proof": base64url(ed25519.Sign(gateway.key, []byte(message))),
	}
	data, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	return gateway.post(ctx, gatewayPath+"/enroll", data, false, nil)
}

func marshalHeartbeat(current report, previous *result) ([]byte, error) {
	payload := struct {
		Report report  `json:"report"`
		Result *result `json:"result,omitempty"`
	}{current, previous}
	data, err := json.Marshal(payload)
	if err != nil || len(data) <= maxHeartbeat {
		return data, err
	}
	// The gateway limits the encoded request, not just the number of models.
	// Retain the command result and the largest inventory prefix that fits.
	remaining := len(data)
	for remaining > maxHeartbeat && len(payload.Report.Models) > 0 {
		last := len(payload.Report.Models) - 1
		item, err := json.Marshal(payload.Report.Models[last])
		if err != nil {
			return nil, err
		}
		payload.Report.Models = payload.Report.Models[:last]
		remaining -= len(item) + 1
	}
	if remaining > maxHeartbeat {
		payload.Report.GPUs = append([]gpuDevice{}, current.GPUs...)
		for i := range payload.Report.GPUs {
			payload.Report.GPUs[i].Processes = nil
		}
	}
	return json.Marshal(payload)
}

func (gateway *gateway) heartbeat(ctx context.Context, current report, previous *result) (reply, error) {
	data, err := marshalHeartbeat(current, previous)
	if err != nil {
		return reply{}, err
	}
	var response reply
	err = gateway.post(ctx, gatewayPath+"/heartbeat", data, true, &response)
	return response, err
}

func randomBytes(size int) []byte {
	data := make([]byte, size)
	rand.Read(data)
	return data
}
