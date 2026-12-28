// SPDX-License-Identifier: EUPL-1.2
package devcontainer

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

func installed(t *testing.T) Tools {
	t.Helper()
	node, e := exec.LookPath("node")
	if e != nil {
		t.Fatal(e)
	}
	root, e := filepath.Abs("../../tools/devcontainer")
	if e != nil {
		t.Fatal(e)
	}
	return Tools{NodePath: node, Root: root}
}
func TestExactCompanionIntegrityAndCLIVersion(t *testing.T) {
	p := installed(t)
	if e := p.Verify(context.Background(), true); e != nil {
		t.Fatal(e)
	}
}
func TestCLIPinMatchesInstallationLock(t *testing.T) {
	read := func(path string, into any) {
		t.Helper()
		raw, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		if err := json.Unmarshal(raw, into); err != nil {
			t.Fatal(err)
		}
	}
	var pins struct {
		CLI map[string]string `json:"devcontainer_cli"`
	}
	var lock struct {
		Packages map[string]json.RawMessage `json:"packages"`
	}
	read("../providers/docker/tool-pins.json", &pins)
	read("../../tools/devcontainer/package-lock.json", &lock)
	var cli struct{ Version, Resolved, Integrity string }
	if err := json.Unmarshal(lock.Packages["node_modules/@devcontainers/cli"], &cli); err != nil {
		t.Fatal(err)
	}
	for field, want := range map[string]string{"version": cli.Version, "url": cli.Resolved, "integrity": cli.Integrity} {
		if want == "" || pins.CLI[field] != want {
			t.Errorf("CLI %s does not match package-lock.json", field)
		}
	}
}

func TestCompanionHashTamperAndSymlinkRefuseBeforeExecution(t *testing.T) {
	original := installed(t)
	for _, symlink := range []bool{false, true} {
		t.Run(map[bool]string{false: "changed", true: "symlink"}[symlink], func(t *testing.T) {
			p := Tools{NodePath: original.NodePath, Root: t.TempDir()}
			if e := os.CopyFS(p.Root, os.DirFS(original.Root)); e != nil {
				t.Fatal(e)
			}
			target := filepath.Join(p.Root, "node_modules/jsonc-parser/lib/umd/main.js")
			if symlink {
				os.Remove(target)
				os.Symlink(filepath.Join(original.Root, "node_modules/jsonc-parser/lib/umd/main.js"), target)
			} else {
				os.WriteFile(target, []byte("throw new Error('CANARY')"), 0600)
			}
			if e := p.Verify(context.Background(), false); e == nil {
				t.Fatal("mutated dependency accepted")
			}
		})
	}
}
