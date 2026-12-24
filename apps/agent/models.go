package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	maxReportedModels  = 250
	fingerprintMaxRead = 64 * 1024
	modelScanInterval  = 60 * time.Second
)

var allowedModelExts = map[string]bool{
	".gguf":        true,
	".safetensors": true,
	".ckpt":        true,
	".pt":          true,
	".bin":         true,
	".onnx":        true,
}

type modelAsset struct {
	RootLabel   string `json:"root_label"`
	RelPath     string `json:"rel_path"`
	Name        string `json:"name"`
	Extension   string `json:"extension"`
	Category    string `json:"category"`
	SizeBytes   int64  `json:"size_bytes"`
	ModifiedAt  int64  `json:"modified_at"`
	Fingerprint string `json:"fingerprint"`
}

type modelProbe struct {
	roots   []string
	lastRun time.Time
	cached  []modelAsset
}

func parseModelDirs(flagValue, envValue string) []string {
	raw := strings.TrimSpace(flagValue)
	if raw == "" {
		raw = strings.TrimSpace(envValue)
	}
	if raw == "" {
		return nil
	}
	seen := make(map[string]bool)
	var roots []string
	for _, part := range strings.Split(raw, ",") {
		cleaned := strings.TrimSpace(part)
		if cleaned == "" {
			continue
		}
		abs, err := filepath.Abs(cleaned)
		if err != nil {
			continue
		}
		resolved, err := filepath.EvalSymlinks(abs)
		if err != nil {
			continue
		}
		if !seen[resolved] {
			seen[resolved] = true
			roots = append(roots, resolved)
		}
	}
	return roots
}

func (p *modelProbe) sample(now time.Time) []modelAsset {
	if len(p.roots) == 0 {
		return nil
	}
	if !p.lastRun.IsZero() && now.Sub(p.lastRun) < modelScanInterval {
		return p.cached
	}
	p.cached = scanModelDirs(p.roots, maxReportedModels)
	p.lastRun = now
	return p.cached
}

func classifyModel(ext, relPath string) string {
	lower := strings.ToLower(relPath)
	switch {
	case ext == ".gguf":
		return "llm"
	case ext == ".onnx":
		return "onnx"
	case strings.Contains(lower, "lora"):
		return "lora"
	case strings.Contains(lower, "vae"):
		return "vae"
	case strings.Contains(lower, "controlnet"):
		return "controlnet"
	case strings.Contains(lower, "embedding"):
		return "embedding"
	case strings.Contains(lower, "checkpoint") || strings.Contains(lower, "unet") || strings.Contains(lower, "diffusion"):
		return "checkpoint"
	case strings.Contains(lower, "ollama") || strings.Contains(lower, "lmstudio") || strings.Contains(lower, "llm"):
		return "llm"
	default:
		return "other"
	}
}

func partialFingerprint(path string, size int64) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	hasher := sha256.New()
	if _, err := io.CopyN(hasher, f, fingerprintMaxRead); err != nil && err != io.EOF {
		return "", err
	}
	fmt.Fprintf(hasher, ":%d", size)
	return hex.EncodeToString(hasher.Sum(nil)), nil
}

func isWithinRoot(root, candidate string) bool {
	rel, err := filepath.Rel(root, candidate)
	if err != nil {
		return false
	}
	if rel == "." {
		return true
	}
	if filepath.IsAbs(rel) || rel == ".." || strings.HasPrefix(rel, ".."+string(os.PathSeparator)) {
		return false
	}
	return true
}

func scanModelDirs(roots []string, limit int) []modelAsset {
	if limit <= 0 {
		limit = maxReportedModels
	}
	var assets []modelAsset
	labels := make(map[string]bool)
	for idx, root := range roots {
		resolvedRoot, err := filepath.EvalSymlinks(root)
		if err != nil {
			continue
		}
		info, err := os.Stat(resolvedRoot)
		if err != nil || !info.IsDir() {
			continue
		}
		base := clip(filepath.Base(resolvedRoot), 100)
		if base == "" || base == "." || base == string(os.PathSeparator) {
			base = fmt.Sprintf("root-%d", idx+1)
		}
		label := base
		for number := 2; labels[label]; number++ {
			suffix := fmt.Sprintf(" (%d)", number)
			label = clip(base, 100-len(suffix)) + suffix
		}
		labels[label] = true
		_ = filepath.WalkDir(resolvedRoot, func(path string, entry fs.DirEntry, walkErr error) error {
			if walkErr != nil {
				return nil
			}
			if len(assets) >= limit {
				return fs.SkipAll
			}
			// Never follow symlinks that escape the configured root.
			if entry.Type()&os.ModeSymlink != 0 {
				return nil
			}
			if entry.IsDir() {
				return nil
			}
			ext := strings.ToLower(filepath.Ext(entry.Name()))
			if !allowedModelExts[ext] {
				return nil
			}
			if !isWithinRoot(resolvedRoot, path) {
				return nil
			}
			rel, err := filepath.Rel(resolvedRoot, path)
			if err != nil {
				return nil
			}
			relSlash := filepath.ToSlash(rel)
			if strings.Contains(relSlash, "\\") || !utf8.ValidString(relSlash) || utf8.RuneCountInString(relSlash) > 500 {
				return nil
			}
			fi, err := entry.Info()
			if err != nil || !fi.Mode().IsRegular() {
				return nil
			}
			fp, err := partialFingerprint(path, fi.Size())
			if err != nil {
				return nil
			}
			assets = append(assets, modelAsset{
				RootLabel:   label,
				RelPath:     relSlash,
				Name:        clip(entry.Name(), 255),
				Extension:   ext,
				Category:    classifyModel(ext, relSlash),
				SizeBytes:   fi.Size(),
				ModifiedAt:  max(0, fi.ModTime().Unix()),
				Fingerprint: fp,
			})
			return nil
		})
		if len(assets) >= limit {
			break
		}
	}
	sort.Slice(assets, func(i, j int) bool {
		if assets[i].RootLabel != assets[j].RootLabel {
			return assets[i].RootLabel < assets[j].RootLabel
		}
		return assets[i].RelPath < assets[j].RelPath
	})
	return assets
}
