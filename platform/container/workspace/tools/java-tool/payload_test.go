package main

import (
	"archive/tar"
	"archive/zip"
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/stretchr/testify/require"
)

func makeArchive(t *testing.T, format string, names []string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "distribution."+format)
	output, err := os.Create(path)
	require.NoError(t, err)
	content := "#!/usr/bin/env bash\nexit 0\n"
	if format == "zip" {
		archive := zip.NewWriter(output)
		for _, name := range names {
			header := &zip.FileHeader{Name: name, Method: zip.Deflate}
			header.SetMode(0755)
			entry, err := archive.CreateHeader(header)
			require.NoError(t, err)
			_, err = entry.Write([]byte(content))
			require.NoError(t, err)
		}
		require.NoError(t, archive.Close())
	} else {
		compressed := gzip.NewWriter(output)
		archive := tar.NewWriter(compressed)
		for _, name := range names {
			require.NoError(t, archive.WriteHeader(&tar.Header{Name: name, Mode: 0755, Size: int64(len(content)), Typeflag: tar.TypeReg}))
			_, err := archive.Write([]byte(content))
			require.NoError(t, err)
		}
		require.NoError(t, archive.Close())
		require.NoError(t, compressed.Close())
	}
	require.NoError(t, output.Close())
	return path
}

func TestArchiveProducesValidatedExecutablePayload(t *testing.T) {
	for _, format := range []string{"zip", "tar.gz"} {
		t.Run(format, func(t *testing.T) {
			archive := makeArchive(t, format, []string{"distribution/bin/sample"})
			payload := filepath.Join(t.TempDir(), "payload")
			require.NoError(t, extractArchive(t.Context(), archive, payload))
			launchers, err := discoverLaunchers(payload, installOptions{executables: []string{"sample=bin/sample"}})
			require.NoError(t, err)
			require.Equal(t, []launcher{{command: "sample", target: "bin/sample"}}, launchers)
		})
	}
}

func TestRejectUnsafePathsAndInvalidLayout(t *testing.T) {
	for _, path := range []string{"../escape", "/absolute", "sample/../escape", "flat-file"} {
		t.Run(path, func(t *testing.T) {
			archive := makeArchive(t, "zip", []string{path})
			staging := filepath.Join(t.TempDir(), "staging")
			require.NoError(t, os.Mkdir(staging, 0700))
			payload := filepath.Join(staging, "payload")
			require.Error(t, extractArchive(t.Context(), archive, payload))
			require.NoDirExists(t, payload)
			require.NoFileExists(t, filepath.Join(staging, "..", "escape"))
		})
	}
}

func TestRejectArchiveLinks(t *testing.T) {
	for _, kind := range []byte{tar.TypeSymlink, tar.TypeLink} {
		t.Run(fmt.Sprint(kind), func(t *testing.T) {
			source := filepath.Join(t.TempDir(), "unsafe.tar")
			file, err := os.Create(source)
			require.NoError(t, err)
			archive := tar.NewWriter(file)
			require.NoError(t, archive.WriteHeader(&tar.Header{Name: "sample/link", Typeflag: kind, Linkname: "/tmp/escape"}))
			require.NoError(t, archive.Close())
			require.NoError(t, file.Close())
			payload := filepath.Join(t.TempDir(), "payload")
			err = extractArchive(t.Context(), source, payload)
			require.ErrorContains(t, err, "unsupported entry")
			require.NoDirExists(t, payload)
		})
	}
}

func TestLibrariesPreserveOrderWithoutCacheDependency(t *testing.T) {
	var files []string
	for _, content := range []string{"app", "dependency"} {
		path := filepath.Join(t.TempDir(), "same-name.jar")
		require.NoError(t, os.WriteFile(path, []byte(content), 0600))
		files = append(files, path)
	}

	payload := t.TempDir()
	classpath, err := prepareLibraries(t.Context(), payload, files)
	require.NoError(t, err)
	require.Len(t, classpath, len(files))
	for index, file := range files {
		require.NoError(t, os.Remove(file))
		data, err := os.ReadFile(filepath.Join(payload, classpath[index]))
		require.NoError(t, err)
		require.Equal(t, []string{"app", "dependency"}[index], string(data))
	}
}

func TestChecksumRejectsMismatch(t *testing.T) {
	archive := makeArchive(t, "zip", []string{"sample/bin/sample"})
	data, err := os.ReadFile(archive)
	require.NoError(t, err)
	require.NoError(t, verifyChecksum(archive, fmt.Sprintf("sha256:%x", sha256.Sum256(data))))
	require.ErrorContains(t, verifyChecksum(archive, "sha256:"+strings.Repeat("0", 64)), "checksum mismatch")
}
