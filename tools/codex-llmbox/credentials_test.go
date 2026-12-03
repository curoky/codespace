package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestCredentialsKeepOnlyTokenAndUTCExpiry(t *testing.T) {
	directory := t.TempDir()
	value := credential{"fixture-token", time.Now().Add(time.Hour)}
	if err := saveCredential(directory, value); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(directory, "llmbox.auth.json")
	if err := os.Chmod(path, 0o644); err != nil {
		t.Fatal(err)
	}
	value.AccessToken = "at-new-fixture"
	if err := saveCredential(directory, value); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(data, &fields); err != nil {
		t.Fatal(err)
	}
	if len(fields) != 2 || fields["access_token"] == nil || fields["expires_at"] == nil || !strings.Contains(string(fields["expires_at"]), "Z") {
		t.Fatalf("Unexpected fields: %s", data)
	}
	for path, mode := range map[string]os.FileMode{directory: 0o700, path: 0o600} {
		info, err := os.Stat(path)
		if err != nil || info.Mode().Perm() != mode {
			t.Fatalf("Invalid permissions for %s: %v", path, err)
		}
	}
	entries, err := os.ReadDir(directory)
	if err != nil || len(entries) != 1 {
		t.Fatalf("Temporary files remain: %v, %v", entries, err)
	}
	token, err := readToken(directory)
	if err != nil || token != "at-new-fixture" {
		t.Fatalf("Unexpected token: %s, %v", token, err)
	}
	if err := saveCredential(directory, credential{"invalid-new", time.Time{}}); err == nil {
		t.Fatal("Invalid credential accepted")
	}
	token, err = readToken(directory)
	if err != nil || token != "at-new-fixture" {
		t.Fatal("Existing credential was replaced")
	}
}

func TestTokenErrorsDoNotDiscloseCache(t *testing.T) {
	for _, data := range []string{
		"private-malformed-cache",
		`{"access_token":"private-expired-token","expires_at":"1970-01-01T00:00:00Z"}`,
		`{"access_token":"private-token","expires_at":123456789}`,
	} {
		directory := t.TempDir()
		if err := os.WriteFile(filepath.Join(directory, "llmbox.auth.json"), []byte(data), 0o600); err != nil {
			t.Fatal(err)
		}
		token, err := readToken(directory)
		if token != "" || err == nil || strings.Contains(err.Error(), "private") {
			t.Fatalf("Credential disclosed: %s, %v", token, err)
		}
	}
}
