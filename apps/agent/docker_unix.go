//go:build linux || darwin

package main

import (
	"context"
	"errors"
	"net"
	"path/filepath"
	"strings"
	"time"
)

func dockerDial(endpoint string) (localDialer, error) {
	path, matched := strings.CutPrefix(endpoint, "unix://")
	if !matched || !filepath.IsAbs(path) || strings.HasPrefix(path, "//") {
		return nil, errors.New("Docker endpoint must be an absolute unix:// socket path")
	}
	dialer := net.Dialer{Timeout: 2 * time.Second}
	return func(ctx context.Context, _, _ string) (net.Conn, error) {
		return dialer.DialContext(ctx, "unix", path)
	}, nil
}
