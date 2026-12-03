package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestDeviceFlowUsesPublicClientAndPreservesCredentialsOnFailure(t *testing.T) {
	for _, tc := range []struct {
		name      string
		status    int
		response  string
		wantToken string
	}{
		{"success", http.StatusOK, `{"access_token":"new-fixture","token_type":"Bearer","expires_in":3600,"refresh_token":"not-retained","scope":"not-retained"}`, "at-new-fixture"},
		{"no-expiry", http.StatusOK, `{"access_token":"new-fixture","token_type":"Bearer"}`, "at-existing-fixture"},
		{"denied", http.StatusBadRequest, `{"error":"access_denied","error_description":"private-upstream-value"}`, "at-existing-fixture"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			directory := t.TempDir()
			if err := saveCredential(directory, credential{"existing-fixture", time.Now().Add(time.Hour)}); err != nil {
				t.Fatal(err)
			}
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if err := r.ParseForm(); err != nil {
					t.Error(err)
				}
				if r.Method != http.MethodPost || r.Form.Get("client_id") != "example-public-client" || r.Form.Has("client_secret") || r.Header.Get("Authorization") != "" {
					t.Errorf("Unexpected OAuth request: %s %s, %v", r.Method, r.URL.Path, r.Form)
				}
				w.Header().Set("Content-Type", "application/json")
				var body string
				switch r.URL.Path {
				case "/oauth2/device/code":
					if r.Form.Get("scope") != "read ciam.device.read" {
						t.Error("Missing scope")
					}
					body = `{"device_code":"fixture-device","user_code":"ABCD","verification_uri":"https://identity.example.org/verify","expires_in":60,"interval":1}`
				case "/oauth2/access_token":
					if r.Form.Get("grant_type") != "urn:ietf:params:oauth:grant-type:device_code" || r.Form.Get("device_code") != "fixture-device" {
						t.Error("Invalid device grant")
					}
					w.WriteHeader(tc.status)
					body = tc.response
				default:
					t.Errorf("Unexpected path: %s", r.URL.Path)
				}
				if _, err := io.WriteString(w, body); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			var output strings.Builder
			err := login(ctx, directory, deviceOAuthConfig(server.URL, "example-public-client"), &output)
			if tc.name == "success" && err != nil {
				t.Fatal(err)
			}
			if tc.name != "success" && (err == nil || strings.Contains(err.Error(), "private")) {
				t.Fatalf("Unexpected authorization result: %v", err)
			}
			if text := output.String(); !strings.Contains(text, "https://identity.example.org/verify\nUser code: ABCD\n") ||
				strings.Contains(text, "new-fixture") || strings.Contains(text, "private-upstream-value") {
				t.Fatalf("Unexpected login output: %q", text)
			}
			token, readErr := readToken(directory)
			if readErr != nil || token != tc.wantToken {
				t.Fatalf("Unexpected stored token: %s, %v", token, readErr)
			}
			data, err := os.ReadFile(filepath.Join(directory, "llmbox.auth.json"))
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(string(data), "refresh_token") || strings.Contains(string(data), "scope") {
				t.Fatal("Unused OAuth fields persisted")
			}
		})
	}
}

func TestLoginDoesNotPollWithoutVerificationInstructions(t *testing.T) {
	for _, tc := range []struct{ name, response string }{
		{"no verification URI", `{"device_code":"fixture-device","user_code":"ABCD","expires_in":60,"interval":1}`},
		{"no user code", `{"device_code":"fixture-device","verification_uri":"https://identity.example.org/verify","expires_in":60,"interval":1}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			directory := t.TempDir()
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path != "/oauth2/device/code" {
					t.Errorf("Unexpected OAuth request: %s", r.URL.Path)
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := io.WriteString(w, tc.response); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			var output strings.Builder
			err := login(ctx, directory, deviceOAuthConfig(server.URL, "example-public-client"), &output)
			if err == nil || !strings.Contains(err.Error(), "incomplete device authorization") || output.Len() != 0 {
				t.Fatalf("Unexpected authorization result: %v, %q", err, output.String())
			}
		})
	}
}

func TestLoadOAuthConfigFromCsecret(t *testing.T) {
	for _, tc := range []struct{ name, domain, clientID, wantErr string }{
		{"success", "printf fixture", "printf example-public-client", ""},
		{"empty domain", ":", "exit 1", "llmbox_oauth_domain is empty"},
		{"empty client ID", "printf fixture", ":", "llmbox_oauth_client_id is empty"},
		{"failed read", "printf fixture", "printf private-stderr >&2; exit 1", "cannot read llmbox_oauth_client_id"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			path := filepath.Join(t.TempDir(), "csecret")
			script := `#!/bin/sh
case "$1:$2" in
  get:llmbox_oauth_domain) ` + tc.domain + ` ;;
  get:llmbox_oauth_client_id) ` + tc.clientID + ` ;;
  *) exit 1 ;;
esac
`
			if err := os.WriteFile(path, []byte(script), 0o700); err != nil {
				t.Fatal(err)
			}
			oauth, err := loadOAuthConfig(t.Context(), path)
			if tc.wantErr != "" {
				if err == nil || !strings.Contains(err.Error(), tc.wantErr) || strings.Contains(err.Error(), "private-stderr") {
					t.Fatalf("Unexpected configuration error: %v", err)
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if oauth.ClientID != "example-public-client" ||
				oauth.Endpoint.DeviceAuthURL != "https://sso.fixture.com/oauth2/device/code" ||
				oauth.Endpoint.TokenURL != "https://sso.fixture.com/oauth2/access_token" {
				t.Fatalf("Unexpected OAuth configuration: %+v", oauth)
			}
		})
	}
}
