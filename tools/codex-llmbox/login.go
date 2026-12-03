package main

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os/exec"
	"path/filepath"
	"time"

	"golang.org/x/oauth2"
)

func login(ctx context.Context, directory string, oauth oauth2.Config, output io.Writer) error {
	ctx = context.WithValue(ctx, oauth2.HTTPClient, &http.Client{
		Timeout:       15 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	})
	handle, err := oauth.DeviceAuth(ctx)
	if err != nil {
		return errors.New("device authorization failed. Check your connection and try again")
	}
	verification := cmp.Or(handle.VerificationURIComplete, handle.VerificationURI)
	if handle.DeviceCode == "" || handle.UserCode == "" || verification == "" || !handle.Expiry.After(time.Now()) {
		return errors.New("the OAuth service returned incomplete device authorization information")
	}
	if _, err := fmt.Fprintf(output, "Complete OAuth authorization in your browser: %s\nUser code: %s\n", verification, handle.UserCode); err != nil {
		return err
	}
	token, err := oauth.DeviceAccessToken(ctx, handle)
	if err != nil {
		return errors.New("device authorization failed or was cancelled. Run the login command again")
	}
	if err := saveCredential(directory, credential{AccessToken: token.AccessToken, ExpiresAt: token.Expiry}); err != nil {
		return err
	}
	_, err = fmt.Fprintf(output, "OAuth credentials saved: %s\n", filepath.Join(directory, credentialFile))
	return err
}

func loadOAuthConfig(ctx context.Context, csecret string) (oauth2.Config, error) {
	get := func(key string) (string, error) {
		value, err := exec.CommandContext(ctx, csecret, "get", key).Output()
		if err != nil {
			return "", fmt.Errorf("cannot read %s with csecret: %w", key, err)
		}
		if len(value) == 0 {
			return "", fmt.Errorf("csecret entry %s is empty", key)
		}
		return string(value), nil
	}
	oauthDomain, err := get("llmbox_oauth_domain")
	if err != nil {
		return oauth2.Config{}, err
	}
	clientID, err := get("llmbox_oauth_client_id")
	if err != nil {
		return oauth2.Config{}, err
	}
	return deviceOAuthConfig("https://sso."+oauthDomain+".com", clientID), nil
}

func deviceOAuthConfig(issuer, clientID string) oauth2.Config {
	return oauth2.Config{
		ClientID: clientID,
		Scopes:   []string{"read", "ciam.device.read"},
		Endpoint: oauth2.Endpoint{
			DeviceAuthURL: issuer + "/oauth2/device/code",
			TokenURL:      issuer + "/oauth2/access_token",
			AuthStyle:     oauth2.AuthStyleInParams,
		},
	}
}
