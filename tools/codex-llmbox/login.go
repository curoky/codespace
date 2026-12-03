package main

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"time"

	"github.com/pelletier/go-toml/v2"
	"golang.org/x/oauth2"
)

const oauthProfileFile = "llmbox.config.toml"

func login(ctx context.Context, directory string, output io.Writer) error {
	oauth, err := loadOAuthConfig(directory)
	if err != nil {
		return err
	}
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

func loadOAuthConfig(directory string) (oauth2.Config, error) {
	data, err := os.ReadFile(filepath.Join(directory, oauthProfileFile))
	if err != nil {
		return oauth2.Config{}, fmt.Errorf("cannot read provider configuration: %w", err)
	}
	var profile struct {
		OAuth struct {
			Issuer   string `toml:"issuer"`
			ClientID string `toml:"client_id"`
		} `toml:"_llmbox"`
	}
	if err := toml.Unmarshal(data, &profile); err != nil {
		return oauth2.Config{}, errors.New("invalid TOML configuration: " + oauthProfileFile)
	}
	if profile.OAuth.Issuer == "" || profile.OAuth.ClientID == "" {
		return oauth2.Config{}, errors.New(oauthProfileFile + ": [_llmbox] requires issuer and client_id")
	}
	return oauth2.Config{
		ClientID: profile.OAuth.ClientID,
		Scopes:   []string{"read", "ciam.device.read"},
		Endpoint: oauth2.Endpoint{
			DeviceAuthURL: profile.OAuth.Issuer + "/oauth2/device/code",
			TokenURL:      profile.OAuth.Issuer + "/oauth2/access_token",
			AuthStyle:     oauth2.AuthStyleInParams,
		},
	}, nil
}
