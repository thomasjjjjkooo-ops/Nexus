package main

import (
	"context"
	"crypto/ed25519"
	"errors"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

func run(ctx context.Context, args []string) error {
	flags := flag.NewFlagSet("nexus-agent", flag.ContinueOnError)
	origin := flags.String("server", "", "HTTPS origin of the Nexus node gateway")
	ca := flags.String("ca", "", "PEM trust root for a private gateway")
	directory := flags.String("state-dir", "", "private directory for the encrypted identity")
	keyPath := flags.String("state-key-file", "", "file containing a base64 32-byte encryption key")
	invitation := flags.String("enroll-token-file", "", "file containing the one-time invitation")
	dockerAddress := flags.String("docker-endpoint", "", "optional local Docker socket or named pipe")
	readOnly := flags.Bool("docker-read-only", false, "allow only Docker inventory and logs")
	scope := flags.String("scope", "host", "metric scope: host or container")
	diskPath := flags.String("disk-path", "", "filesystem path to monitor (defaults to state directory)")
	modelDirsFlag := flags.String("model-dirs", "", "comma-separated allowlisted read-only directories to scan for model files")
	interval := flags.Duration("heartbeat", 5*time.Second, "interval between heartbeats (2s–10s)")
	showVersion := flags.Bool("version", false, "print the agent version")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *showVersion {
		fmt.Println(version)
		return nil
	}
	if *origin == "" || *directory == "" || *keyPath == "" || flags.NArg() != 0 {
		return errors.New("server, state-dir and state-key-file are required")
	}
	if *scope != "host" && *scope != "container" {
		return errors.New("scope must be host or container")
	}
	if *interval < 2*time.Second || *interval > 10*time.Second {
		return errors.New("heartbeat must be between 2s and 10s")
	}
	if *diskPath == "" {
		path, err := filepath.Abs(*directory)
		if err != nil {
			return err
		}
		*diskPath = path
	}
	engine, err := newDocker(*dockerAddress, *readOnly)
	if err != nil {
		return err
	}
	file, err := openStore(*directory, *keyPath)
	if err != nil {
		return err
	}
	defer file.lock.Unlock()
	state, err := file.open()
	if err != nil {
		return err
	}
	gateway, err := newGateway(*origin, *ca, ed25519.NewKeyFromSeed(state.Seed))
	if err != nil {
		return err
	}
	log.Printf("node %s started", gateway.nodeID[:12])
	var previousError string
	var graphics gpuProbe
	models := modelProbe{roots: parseModelDirs(*modelDirsFlag, os.Getenv("NEXUS_AGENT_MODEL_DIRS"))}
	for ctx.Err() == nil {
		gather, cancel := context.WithTimeout(ctx, 4*time.Second)
		snapshot := collect(gather, *scope, *diskPath, engine)
		cancel()
		gpuContext, finishProbe := context.WithTimeout(ctx, 3*time.Second)
		snapshot.GPUs = graphics.sample(gpuContext, *scope)
		finishProbe()
		snapshot.Models = models.sample(time.Now())

		reply, err := gateway.heartbeat(ctx, snapshot, state.Pending)
		if errors.Is(err, gatewayStatus(http.StatusUnauthorized)) && !state.Registered && *invitation != "" {
			text, readError := os.ReadFile(*invitation)
			if readError != nil {
				return fmt.Errorf("read invitation: %w", readError)
			}
			if err = gateway.enroll(ctx, strings.TrimSpace(string(text))); err == nil {
				// A signed heartbeat also succeeds if the enrollment response was lost.
				continue
			}
		}
		if err == nil {
			if previousError != "" || !state.Registered {
				log.Print("gateway connection established")
				previousError = ""
			}
			if !state.Registered || (state.Pending != nil && state.Pending.ID == reply.Acknowledged) {
				state.Registered = true
				if state.Pending != nil && state.Pending.ID == reply.Acknowledged {
					state.Pending = nil
				}
				if err := file.save(state); err != nil {
					return err
				}
			}
			if reply.Command != nil && state.Pending == nil && reply.Command.ID != state.LastCommand {
				state.LastCommand = reply.Command.ID
				if err := file.save(state); err != nil {
					return err
				}
				outcome := execute(ctx, engine, *reply.Command)
				state.Pending = &outcome
				if err := file.save(state); err != nil {
					return err
				}
				continue
			}
		} else if message := err.Error(); message != previousError && ctx.Err() == nil {
			log.Printf("gateway heartbeat unavailable: %s", message)
			previousError = message
		}
		select {
		case <-ctx.Done():
		case <-time.After(*interval):
		}
	}
	return nil
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if err := run(ctx, os.Args[1:]); err != nil && !errors.Is(err, flag.ErrHelp) {
		log.Fatal(err)
	}
}
