package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"syscall"

	"github.com/spf13/cobra"
)

func run(ctx context.Context, args []string, stdout, stderr io.Writer) error {
	app := &cobra.Command{
		Use: "codex-llmbox", Short: "Connect native Codex to LLMBox",
		SilenceErrors: true, SilenceUsage: true,
		CompletionOptions: cobra.CompletionOptions{DisableDefaultCmd: true},
	}
	app.SetArgs(args)
	app.SetOut(stdout)
	app.SetErr(stderr)
	execute := func(cmd *cobra.Command, _ []string) error {
		home, err := os.UserHomeDir()
		if err != nil {
			return err
		}
		codexDir := filepath.Join(home, ".codex")
		if cmd.Name() == "login" {
			csecret := filepath.Join(home, "workspace", "codespace", "tools", "csecret", "csecret.sh")
			if runtime.GOOS == "linux" {
				csecret = "/opt/csecret/csecret.sh"
			}
			oauth, err := loadOAuthConfig(cmd.Context(), csecret)
			if err != nil {
				return err
			}
			return login(cmd.Context(), codexDir, oauth, cmd.ErrOrStderr())
		}
		token, err := readToken(codexDir)
		if err != nil {
			return err
		}
		_, err = fmt.Fprintln(cmd.OutOrStdout(), token)
		return err
	}
	app.AddCommand(
		&cobra.Command{Use: "login", Short: "Sign in with OAuth device authorization", Args: cobra.NoArgs, RunE: execute},
		&cobra.Command{Use: "token", Short: "Print the stored access token for Codex", Args: cobra.NoArgs, RunE: execute},
	)
	return app.ExecuteContext(ctx)
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, os.Args[1:], os.Stdout, os.Stderr); err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
}
