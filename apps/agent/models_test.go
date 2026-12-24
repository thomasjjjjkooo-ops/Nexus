package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

func TestModelDirsDisambiguateMatchingNamesWithoutBreakingUTF8(t *testing.T) {
	base := t.TempDir()
	label := strings.Repeat("权", 40)
	roots := []string{filepath.Join(base, "a", label), filepath.Join(base, "b", label)}
	for _, root := range roots {
		if err := os.MkdirAll(root, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "base.gguf"), []byte("shared"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	items := scanModelDirs(roots, 10)
	if len(items) != 2 || !utf8.ValidString(items[0].RootLabel) || items[0].RootLabel != label || items[1].RootLabel != label+" (2)" {
		t.Fatalf("unexpected model labels: %+v", items)
	}
}

func TestScanModelDirsFiltersExtensionsAndIgnoresSymlinkEscapes(t *testing.T) {
	root := t.TempDir()
	outside := t.TempDir()

	loraDir := filepath.Join(root, "loras")
	if err := os.MkdirAll(loraDir, 0o755); err != nil {
		t.Fatal(err)
	}
	ggufPath := filepath.Join(root, "qwen3-8b.gguf")
	loraPath := filepath.Join(loraDir, "style.safetensors")
	ignoredPath := filepath.Join(root, "notes.txt")
	outsideModel := filepath.Join(outside, "secret.gguf")

	for _, item := range []struct {
		path string
		data string
	}{
		{ggufPath, "gguf-header-payload"},
		{loraPath, "safetensors-lora-payload"},
		{ignoredPath, "should be ignored"},
		{outsideModel, "must not escape"},
	} {
		if err := os.WriteFile(item.path, []byte(item.data), 0o600); err != nil {
			t.Fatal(err)
		}
	}

	// Best-effort symlink test (Windows without developer mode may disallow symlinks).
	_ = os.Symlink(outsideModel, filepath.Join(root, "escape.gguf"))

	found := scanModelDirs([]string{root}, 50)
	if len(found) != 2 {
		t.Fatalf("expected 2 model files, got %d: %+v", len(found), found)
	}

	byRel := map[string]modelAsset{}
	for _, m := range found {
		byRel[m.RelPath] = m
	}

	gguf, ok := byRel["qwen3-8b.gguf"]
	if !ok {
		t.Fatalf("missing gguf model in %+v", byRel)
	}
	if gguf.Category != "llm" || gguf.Extension != ".gguf" || gguf.SizeBytes != int64(len("gguf-header-payload")) {
		t.Fatalf("unexpected gguf metadata: %+v", gguf)
	}
	if len(gguf.Fingerprint) != 64 {
		t.Fatalf("expected 64-char sha256 fingerprint, got %q", gguf.Fingerprint)
	}

	lora, ok := byRel["loras/style.safetensors"]
	if !ok {
		t.Fatalf("missing lora model in %+v", byRel)
	}
	if lora.Category != "lora" || lora.Extension != ".safetensors" {
		t.Fatalf("unexpected lora metadata: %+v", lora)
	}

	// Verify caching probe returns cached slice within interval
	probe := modelProbe{roots: []string{root}}
	t0 := time.Now()
	first := probe.sample(t0)
	if len(first) != 2 {
		t.Fatalf("expected 2 cached assets, got %d", len(first))
	}
	second := probe.sample(t0.Add(5 * time.Second))
	if len(second) != 2 {
		t.Fatalf("expected cached result, got %d", len(second))
	}
}
