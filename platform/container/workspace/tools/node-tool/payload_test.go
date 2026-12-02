package main

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/require"
)

func TestRejectExistingPackageAndLauncher(t *testing.T) {
	for _, test := range []struct{ name, existing string }{
		{"sample", "envs/sample"},
		{"sample", "bin/sample"},
		{"@example/sample", "envs/@example/sample"},
		{"@example/sample", "bin/sample"},
	} {
		t.Run(test.name+"/"+test.existing, func(t *testing.T) {
			root := t.TempDir()
			staging := filepath.Join(root, "staging")
			require.NoError(t, os.Mkdir(staging, 0700))
			path := filepath.Join(root, test.existing)
			require.NoError(t, os.MkdirAll(filepath.Dir(path), 0755))
			require.NoError(t, os.WriteFile(path, []byte("original"), 0600))

			err := exposeTool(root, staging, "/bound/node", installedTool{name: test.name, bins: []string{"sample"}})
			require.Error(t, err)
			contents, err := os.ReadFile(path)
			require.NoError(t, err)
			require.Equal(t, "original", string(contents))
			require.DirExists(t, staging)
			if test.existing == "bin/sample" {
				require.NoDirExists(t, filepath.Join(root, "envs", test.name))
			}
		})
	}
}
