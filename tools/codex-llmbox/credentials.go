package main

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/google/renameio/v2"
)

const credentialFile = "llmbox.auth.json"

type credential struct {
	AccessToken string    `json:"access_token"`
	ExpiresAt   time.Time `json:"expires_at"`
}

func (value credential) valid() bool {
	return value.AccessToken != "" && time.Until(value.ExpiresAt) > 2*time.Minute
}

func saveCredential(directory string, value credential) error {
	if !value.valid() {
		return errors.New("invalid OAuth credentials or expiry. Existing credentials were not replaced")
	}
	value.ExpiresAt = value.ExpiresAt.UTC()
	data, err := json.Marshal(value)
	if err != nil {
		return errors.New("cannot encode OAuth credentials")
	}
	if err := os.MkdirAll(directory, 0o700); err != nil {
		return err
	}
	if err := os.Chmod(directory, 0o700); err != nil {
		return err
	}
	// Do not inherit permissions from an existing credential file.
	pending, err := renameio.NewPendingFile(filepath.Join(directory, credentialFile),
		renameio.WithTempDir(directory), renameio.WithStaticPermissions(0o600))
	if err != nil {
		return err
	}
	defer pending.Cleanup() //nolint:errcheck // Keep the write error; cleanup is a no-op after a successful publish.
	if _, err := pending.Write(append(data, '\n')); err != nil {
		return err
	}
	return pending.CloseAtomicallyReplace()
}

func readToken(directory string) (string, error) {
	data, err := os.ReadFile(filepath.Join(directory, credentialFile))
	if err != nil {
		return "", errors.New("cannot read OAuth credentials. Run the login command")
	}
	var value credential
	if err := json.Unmarshal(data, &value); err != nil || !value.valid() {
		return "", errors.New("stored OAuth credentials are invalid, expired or will expire soon. Run the login command")
	}
	return "at-" + strings.TrimPrefix(value.AccessToken, "at-"), nil
}
