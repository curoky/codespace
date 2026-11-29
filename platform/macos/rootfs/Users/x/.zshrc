export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_RUNTIME_DIR="$XDG_CACHE_HOME/runtime"
export TMPDIR="$XDG_CACHE_HOME/tmp"

typeset -g +x ZSH="$HOME/.local/store/zsh-plugins/share/oh-my-zsh"
typeset -g +x ZSH_CACHE_DIR="$XDG_CACHE_HOME/oh-my-zsh"
typeset -g +x HISTFILE="$HOME/.zsh_history"

mkdir -p \
  "$XDG_CACHE_HOME" \
  "$XDG_CONFIG_HOME" \
  "$XDG_DATA_HOME" \
  "$XDG_RUNTIME_DIR" \
  "$TMPDIR" \
  "$ZSH_CACHE_DIR"

export KRB5CCNAME="FILE:/tmp/krb5_ccache"
export NPM_CONFIG_CACHE="$XDG_CACHE_HOME/npm"
export RUFF_CACHE_DIR="$XDG_CACHE_HOME/ruff"
export MYPY_CACHE_DIR="$XDG_CACHE_HOME/mypy"
export TMUX_CONF_LOCAL="$XDG_CONFIG_HOME/tmux/tmux.conf.local"
export GOPROXY="https://goproxy.cn,direct"
export HOMEBREW_NO_ANALYTICS=1
export HOMEBREW_NO_AUTO_UPDATE=1
export UV_SYSTEM_CERTS=true
export UV_TOOL_DIR="$HOME/.local/opt/uv/tools"
export UV_TOOL_BIN_DIR="$HOME/.local/opt/uv/bin"
export UV_PYTHON_INSTALL_DIR="$HOME/.local/opt/uv/python"
export UV_PYTHON_BIN_DIR="$HOME/.local/opt/uv/bin"
export JAVA_HOME="$HOME/.local/opt/java/openjdk27"
export CARGO_HOME="$HOME/.cargo"
export RUSTUP_HOME="$HOME/.local/opt/rust/rustup"
export TRAECLI_TRACE_ENABLED=false
export TRAECLI_TRACE_INGEST_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_METRICS_ENDPOINT="http://127.0.0.1:1"
export TRAECLI_FILE_LOG_ENDPOINT="http://127.0.0.1:1"
export TRAE_ACTIVE_FEEDBACK_REPORT_ENDPOINT="http://127.0.0.1:1"
export TRAEX_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
export TRAECLI_FEEDBACK_UPLOAD_BASE_URL="http://127.0.0.1:1"
export TRAE_SEED_SUPER_RELAY_ENABLED=true

eval "$(/opt/homebrew/bin/brew shellenv)"

if [[ -r /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]]; then
  source /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
fi

typeset -U path PATH
path=(
  "$HOME/.local/bin"
  "$HOME/.local/opt/uv/bin"
  "$HOME/.local/opt/node/tools/bin"
  "$HOME/.local/opt/node"
  "$HOME/.local/opt/node/nodejs26/bin"
  "$HOME/go/bin"
  "$HOME/.local/opt/go/go1.27/bin"
  "$HOME/.local/profile/go/bin"
  "$CARGO_HOME/bin"
  "$HOME/.local/opt/rust/cargo/bin"
  "$HOME/.local/opt/java"
  "$HOME/.local/opt/java/tools/bin"
  "$JAVA_HOME/bin"
  "${path[@]}"
)

typeset -U fpath FPATH
fpath=(
  "$HOME/.local/share/zsh/site-functions"
  "$RUSTUP_HOME/toolchains/1.100.0-aarch64-apple-darwin/share/zsh/site-functions"
  "$ZSH/custom/plugins/zsh-completions/src"
  "${fpath[@]}"
)

typeset -ga ZSH_HIGHLIGHT_HIGHLIGHTERS=(main brackets cursor)
typeset -g +x ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE=40
typeset -g +x ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=244"

autoload -Uz compinit
compinit -i -d "$ZSH_CACHE_DIR/zcompdump"

source "$ZSH/lib/history.zsh"
setopt hist_find_no_dups hist_save_no_dups

source "$ZSH/lib/completion.zsh"
source "$ZSH/lib/key-bindings.zsh"
source "$ZSH/lib/directories.zsh"
source "$ZSH/lib/git.zsh"
source "$ZSH/plugins/extract/extract.plugin.zsh"
source "$ZSH/plugins/git/git.plugin.zsh"

source "$HOME/.local/store/zsh-plugins/share/oh-my-zsh/custom/plugins/starship/starship.plugin.zsh"
source "$HOME/.local/store/zsh-plugins/share/oh-my-zsh/custom/plugins/atuin/atuin.plugin.zsh"
source "$ZSH/custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh"

source "$XDG_CONFIG_HOME/zsh/functions.zsh"
source "$XDG_CONFIG_HOME/zsh/git.zsh"
source "$XDG_CONFIG_HOME/zsh/aliases.zsh"

# Must remain last so every ZLE widget is instrumented.
source "$ZSH/custom/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh"
