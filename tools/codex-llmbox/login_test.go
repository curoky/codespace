package main

import (
	"context"
	"fmt"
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
			writeLoginProfile(t, directory, server.URL)
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			var output strings.Builder
			err := login(ctx, directory, &output)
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
			writeLoginProfile(t, directory, server.URL)
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			var output strings.Builder
			err := login(ctx, directory, &output)
			if err == nil || !strings.Contains(err.Error(), "incomplete device authorization") || output.Len() != 0 {
				t.Fatalf("Unexpected authorization result: %v, %q", err, output.String())
			}
		})
	}
}

func TestLoginRequiresValidProfile(t *testing.T) {
	for _, tc := range []struct{ name, profile, want string }{
		{"missing file", "", "llmbox.config.toml"},
		{"malformed", "private-malformed-TOML", "invalid TOML"},
		{"missing issuer", "[_llmbox]\nclient_id = 'example-client'\n", "issuer"},
		{"missing client ID", "[_llmbox]\nissuer = 'http://127.0.0.1:1'\n", "client_id"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			directory := t.TempDir()
			if tc.profile != "" {
				if err := os.WriteFile(filepath.Join(directory, "llmbox.config.toml"), []byte(tc.profile), 0o600); err != nil {
					t.Fatal(err)
				}
			}
			err := login(t.Context(), directory, io.Discard)
			if err == nil || !strings.Contains(err.Error(), tc.want) || strings.Contains(err.Error(), "private") {
				t.Fatalf("Unexpected configuration error: %v", err)
			}
		})
	}
}

func writeLoginProfile(t *testing.T, directory, issuer string) {
	t.Helper()
	profile := fmt.Sprintf(`model_provider = "llmbox"

[_llmbox]
issuer = %q
client_id = "example-public-client"
`, issuer)
	if err := os.WriteFile(filepath.Join(directory, "llmbox.config.toml"), []byte(profile), 0o600); err != nil {
		t.Fatal(err)
	}
}
