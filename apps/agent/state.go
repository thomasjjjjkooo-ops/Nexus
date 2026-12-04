package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/gofrs/flock"
)

const stateVersion = "nexus-agent-state-v1"

type agentState struct {
	Seed        []byte  `json:"seed"`
	Registered  bool    `json:"registered"`
	LastCommand string  `json:"last_command"`
	Pending     *result `json:"pending,omitempty"`
}

type store struct {
	path string
	seal cipher.AEAD
	lock *flock.Flock
}

func openStore(directory, keyPath string) (*store, error) {
	keyData, err := os.ReadFile(keyPath)
	if err != nil {
		return nil, fmt.Errorf("read state encryption key: %w", err)
	}
	key, err := base64.StdEncoding.DecodeString(strings.TrimSpace(string(keyData)))
	if err != nil || len(key) != 32 {
		return nil, errors.New("state encryption key must be 32 bytes encoded as base64")
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	seal, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(directory, 0o700); err != nil {
		return nil, err
	}
	info, err := os.Stat(directory)
	if err != nil {
		return nil, err
	}
	if !info.IsDir() || (runtime.GOOS != "windows" && info.Mode().Perm()&0o077 != 0) {
		return nil, errors.New("state directory must be private (mode 0700 on Unix)")
	}
	lock := flock.New(filepath.Join(directory, "agent.lock"))
	locked, err := lock.TryLock()
	if err != nil {
		return nil, err
	}
	if !locked {
		return nil, errors.New("another agent is using this state directory")
	}
	return &store{path: filepath.Join(directory, "identity.bin"), seal: seal, lock: lock}, nil
}

func (store *store) open() (agentState, error) {
	encrypted, err := os.ReadFile(store.path)
	if errors.Is(err, os.ErrNotExist) {
		state := agentState{Seed: randomBytes(ed25519.SeedSize)}
		return state, store.save(state)
	}
	if err != nil {
		return agentState{}, err
	}
	plain, err := store.seal.Open(nil, nil, encrypted, []byte(stateVersion))
	if err != nil {
		return agentState{}, errors.New("agent identity could not be decrypted")
	}
	var state agentState
	if json.Unmarshal(plain, &state) != nil || len(state.Seed) != ed25519.SeedSize {
		return agentState{}, errors.New("agent identity file is invalid")
	}
	return state, nil
}

func (store *store) save(state agentState) error {
	data, err := json.Marshal(state)
	if err != nil {
		return err
	}
	encrypted := store.seal.Seal(nil, nil, data, []byte(stateVersion))
	file, err := os.CreateTemp(filepath.Dir(store.path), ".identity-")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	if _, err := file.Write(encrypted); err != nil {
		file.Close()
		return err
	}
	if err := file.Sync(); err != nil {
		file.Close()
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	return os.Rename(file.Name(), store.path)
}
