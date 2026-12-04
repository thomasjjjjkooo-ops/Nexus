package main

import (
	"context"
	"errors"
	"net"
	"time"

	"github.com/Microsoft/go-winio"
)

func dockerDial(endpoint string) (localDialer, error) {
	if endpoint != "npipe:////./pipe/docker_engine" {
		return nil, errors.New("Docker endpoint must be the local docker_engine named pipe")
	}
	return func(ctx context.Context, _, _ string) (net.Conn, error) {
		timeout, cancel := context.WithTimeout(ctx, 2*time.Second)
		defer cancel()
		return winio.DialPipeContext(timeout, `\\.\pipe\docker_engine`)
	}, nil
}
