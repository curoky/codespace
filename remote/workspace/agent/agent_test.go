package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

func executable(t *testing.T, path, content string) {
	t.Helper()
	require.NoError(t, os.MkdirAll(filepath.Dir(path), 0755))
	require.NoError(t, os.WriteFile(path, []byte(content), 0755))
}

func setupAgent(t *testing.T, sources []repositorySource) *workspaceAgent {
	t.Helper()
	home := t.TempDir()
	checkout := filepath.Join(home, "checkout")
	executable(t, checkout, "#!/usr/bin/env bash\nexit 0\n")
	require.NoError(t, os.MkdirAll(filepath.Join(home, ".ssh"), 0700))
	require.NoError(t, os.WriteFile(filepath.Join(home, ".ssh/git_deploy_key_ed25519.pub"), []byte("ssh-ed25519 PUBLIC\n"), 0600))
	return newAgent(sources, filepath.Join(home, "open path"), home, checkout)
}

func TestProviderWaitCancellation(t *testing.T) {
	worker := setupAgent(t, []repositorySource{{Type: "github", CloneURL: "git@example.com:repo.git"}})
	executable(t, filepath.Join(worker.home, "bin/git"), "#!/usr/bin/env bash\nprintf 'Permission denied (publickey)' >&2\nexit 128\n")
	t.Setenv("PATH", filepath.Join(worker.home, "bin")+":"+os.Getenv("PATH"))
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan struct{})
	go func() { defer close(done); worker.bootstrap(ctx) }()
	require.Eventually(t, func() bool { return worker.snapshot().State == "awaiting-provider" }, time.Second, time.Millisecond)
	cancel()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("bootstrap ignored cancellation")
	}
	require.Equal(t, "failed", worker.snapshot().State)
}

func TestProviderNetworkErrorAndBoundedFailure(t *testing.T) {
	worker := setupAgent(t, []repositorySource{{Type: "github", CloneURL: "git@example.com:repo.git"}})
	executable(t, filepath.Join(worker.home, "bin/git"), "#!/usr/bin/env bash\nprintf 'Could not resolve hostname' >&2\nexit 128\n")
	t.Setenv("PATH", filepath.Join(worker.home, "bin")+":"+os.Getenv("PATH"))
	worker.bootstrap(t.Context())
	require.Equal(t, "failed", worker.snapshot().State)
	require.Contains(t, *worker.snapshot().Error, "Could not resolve hostname")
	require.Error(t, worker.authorizeProvider())
	executable(t, filepath.Join(worker.home, "bin/git"), "#!/usr/bin/env bash\nprintf '%s' '"+strings.Repeat("long error", 1000)+"' >&2\nexit 128\n")
	worker.bootstrap(t.Context())
	require.Len(t, []rune(*worker.snapshot().Error), 4096)
}

func git(t *testing.T, args ...string) string {
	t.Helper()
	cmd := exec.Command("git", args...)
	cmd.Env = append(os.Environ(), "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null")
	output, err := cmd.CombinedOutput()
	require.NoError(t, err, "%s", output)
	return string(output)
}

func TestActualGitState(t *testing.T) {
	for _, state := range []string{"missing", "not-repository", "empty", "orphan", "detached", "dirty", "checkpoint", "pushed"} {
		t.Run(state, func(t *testing.T) {
			worker := setupAgent(t, nil)
			checkout := filepath.Join(worker.home, "repository")
			if state != "missing" {
				require.NoError(t, os.Mkdir(checkout, 0755))
			}
			if state != "missing" && state != "not-repository" {
				git(t, "init", "-q", checkout)
			}
			if state == "orphan" || state == "detached" || state == "checkpoint" || state == "pushed" {
				git(t, "-C", checkout, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-qm", "unpublished commit")
			}
			if state == "orphan" {
				git(t, "-C", checkout, "checkout", "--orphan", "new-branch")
			}
			if state == "detached" {
				git(t, "-C", checkout, "checkout", "--detach")
				for ref := range strings.SplitSeq(strings.TrimSpace(git(t, "-C", checkout, "for-each-ref", "--format=%(refname)", "refs/heads")), "\n") {
					git(t, "-C", checkout, "update-ref", "-d", ref)
				}
			}
			if state == "checkpoint" || state == "pushed" {
				git(t, "-C", checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
				if state == "checkpoint" {
					cmd := exec.Command("git", "-C", checkout, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "checkpoint")
					output, err := cmd.CombinedOutput()
					require.NoError(t, err, "%s", output)
					git(t, "-C", checkout, "update-ref", "refs/agents/checkpoints/test", strings.TrimSpace(string(output)))
				}
			}
			if state == "dirty" {
				require.NoError(t, os.WriteFile(filepath.Join(checkout, "untracked.txt"), []byte("local work"), 0644))
			}
			worker.sources = []repositorySource{{Type: "git", CheckoutPath: checkout}}
			result, err := worker.gitState(t.Context())
			if state == "missing" || state == "not-repository" {
				require.Error(t, err)
				return
			}
			require.NoError(t, err)
			require.Equal(t, state == "dirty", result.Uncommitted)
			require.Equal(t, state == "orphan" || state == "detached", result.Unpushed)
		})
	}
}

func TestCommandTimeout(t *testing.T) {
	worker := setupAgent(t, nil)
	_, err := worker.run(t.Context(), time.Millisecond, "sleep", "10")
	require.Error(t, err)
}

func TestInstalledCredentialCommands(t *testing.T) {
	worker := setupAgent(t, nil)
	executable(t, filepath.Join(worker.home, ".local/opt/t3code/t3"),
		"#!/usr/bin/env bash\nprintf '%s\\n' '{\"credential\":\"fixture-code\"}'\n")
	executable(t, filepath.Join(worker.home, ".local/opt/csecret/csecret.sh"),
		"#!/usr/bin/env bash\nprintf '%s\\n' 'fixture-password'\n")
	pairing, err := worker.pairT3(t.Context())
	require.NoError(t, err)
	require.Equal(t, "fixture-code", pairing.Credential)
	connection, err := worker.paseoPassword(t.Context())
	require.NoError(t, err)
	require.Equal(t, "fixture-password", connection.Password)
}

func TestT3PairingKeepsCommandOutputOutOfErrors(t *testing.T) {
	worker := setupAgent(t, nil)
	worker.bootstrap(t.Context())
	for _, script := range []string{
		"printf 'sensitive' >&2; printf 'sensitive'; exit 1",
		"printf '{\"credential\":\"sensitive\",bad}'",
	} {
		executable(t, filepath.Join(worker.home, ".local/opt/t3code/t3"), "#!/usr/bin/env bash\n"+script+"\n")
		response := httptest.NewRecorder()
		worker.handler().ServeHTTP(response, httptest.NewRequest(http.MethodPost, "/t3code/pair", nil))
		require.Equal(t, 500, response.Code)
		require.NotContains(t, response.Body.String(), "sensitive")
		require.Equal(t, "no-store", response.Header().Get("Cache-Control"))
	}
}

func TestPaseoPasswordRequiresReadyAndKeepsOutputOutOfErrors(t *testing.T) {
	worker := setupAgent(t, nil)
	response := httptest.NewRecorder()
	worker.handler().ServeHTTP(response, httptest.NewRequest(http.MethodPost, "/paseo/connection", nil))
	require.Equal(t, 409, response.Code)
	worker.bootstrap(t.Context())
	for _, script := range []string{
		"printf 'sensitive' >&2; printf 'sensitive'; exit 1",
		"printf '   \\n'",
	} {
		executable(t, filepath.Join(worker.home, ".local/opt/csecret/csecret.sh"), "#!/usr/bin/env bash\n"+script+"\n")
		response = httptest.NewRecorder()
		worker.handler().ServeHTTP(response, httptest.NewRequest(http.MethodPost, "/paseo/connection", nil))
		require.Equal(t, 500, response.Code)
		require.NotContains(t, response.Body.String(), "sensitive")
		require.Equal(t, "no-store", response.Header().Get("Cache-Control"))
	}
}

func TestInvalidBootstrapInputDoesNotCreateSocket(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("CODESPACE_OPEN_PATH", t.TempDir())
	for _, source := range []string{"null", "{}", "[] {}", `[{"type":"unsupported"}]`, `[{"type":"git","extra":true}]`} {
		t.Run(source, func(t *testing.T) {
			t.Setenv("CODESPACE_SOURCES", source)
			socket := filepath.Join(t.TempDir(), "agent.sock")
			require.Error(t, serve(t.Context(), socket, "/missing"))
			require.NoFileExists(t, socket)
		})
	}
}

func TestUnixSocketPermissionsAndShutdown(t *testing.T) {
	// macOS Unix socket paths must fit within 103 bytes.
	t.Setenv("TMPDIR", "/tmp")
	t.Setenv("HOME", t.TempDir())
	t.Setenv("CODESPACE_SOURCES", "[]")
	t.Setenv("CODESPACE_OPEN_PATH", t.TempDir())
	socket := filepath.Join(t.TempDir(), "agent.sock")
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)
	go func() { done <- serve(ctx, socket, "/missing") }()
	defer func() {
		cancel()
		require.NoError(t, <-done)
		require.NoFileExists(t, socket)
	}()
	require.Eventually(t, func() bool {
		info, err := os.Stat(socket)
		return err == nil && info.Mode().Perm() == 0666
	}, time.Second, time.Millisecond)
}

func TestMultipleRepositoriesAndDetailLimit(t *testing.T) {
	worker := setupAgent(t, nil)
	for index := range 2 {
		checkout := filepath.Join(worker.home, fmt.Sprint(index))
		git(t, "init", "-q", checkout)
		worker.sources = append(worker.sources, repositorySource{Type: "git", CheckoutPath: checkout})
		if index == 0 {
			for file := range 25 {
				require.NoError(t, os.WriteFile(filepath.Join(checkout, fmt.Sprint(file)), nil, 0644))
			}
		} else {
			git(t, "-C", checkout, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-qm", "unpublished")
		}
	}
	result, err := worker.gitState(t.Context())
	require.NoError(t, err)
	require.True(t, result.Uncommitted)
	require.True(t, result.Unpushed)
	require.Len(t, result.Detail, 20)
}
