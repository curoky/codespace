# environment
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_RUNTIME_DIR="$XDG_CACHE_HOME/runtime"
export TMPDIR="$XDG_CACHE_HOME/tmp"

typeset -U path PATH
source /etc/profile.d/app.sh

# Shell settings precede plugins and user overrides.
ZSH=/usr/local/store/zsh-plugins/share/oh-my-zsh
ZSH_CACHE_DIR="$XDG_CACHE_HOME/oh-my-zsh"
HISTFILE="$HOME/.zsh_history"
ZSH_HIGHLIGHT_HIGHLIGHTERS=(main brackets cursor)
ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE=40
ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=244"

mkdir -p \
  "$XDG_CACHE_HOME" \
  "$XDG_CONFIG_HOME" \
  "$XDG_DATA_HOME" \
  "$XDG_RUNTIME_DIR" \
  "$TMPDIR" \
  "$ZSH_CACHE_DIR"

# container
ulimit -Sn 1024768 2>/dev/null || true

if [[ -r /run/s6/container_environment/HTTP_PROXY ]]; then
  proxy_url="$(</run/s6/container_environment/HTTP_PROXY)"
  export http_proxy="$proxy_url"
  export HTTP_PROXY="$proxy_url"
  export https_proxy="$proxy_url"
  export HTTPS_PROXY="$proxy_url"
  export all_proxy="$proxy_url"
  export ALL_PROXY="$proxy_url"
  export no_proxy="localhost,127.0.0.1,host.containers.internal,192.168.0.0/16,10.0.0.0/8,releases.nixos.org"
  export NO_PROXY="$no_proxy"
  unset proxy_url
fi

# conda
source "$HOME/.local/opt/conda/etc/profile.d/conda.sh"

# history
source "$ZSH/lib/history.zsh"
setopt HIST_FIND_NO_DUPS HIST_SAVE_NO_DUPS

# completions
typeset -U fpath FPATH
fpath=(
  "$HOME/.local/share/zsh/site-functions"
  /usr/local/share/zsh/site-functions
  "$ZSH/custom/plugins/zsh-completions/src"
  "$ZSH/custom/plugins/conda-zsh-completion"
  "$HOME/.nix-profile/share/zsh/site-functions"
  /opt/toolpack/usr/local/profile/go/share/zsh/site-functions
  /usr/local/store/radare2/share/zsh/site-functions
  "$HOME/.local/opt/rust/rustup/toolchains/1.100.0-x86_64-unknown-linux-gnu/share/zsh/site-functions"
  "${fpath[@]}"
)

# Plugins below register completions through compdef.
autoload -Uz compinit
compinit -i -d "$ZSH_CACHE_DIR/zcompdump"
source "$ZSH/lib/completion.zsh"

# Generic host matches make _ssh_hosts return before reading SSH config/Include.
zstyle ':completion:*:ssh:*:hosts' hosts
# The remote target is a host; do not enumerate local users as user@ candidates.
zstyle ':completion:*:*:ssh:argument-1:*' tag-order hosts -

# oh-my-zsh
source "$ZSH/lib/key-bindings.zsh"
source "$ZSH/lib/directories.zsh"
source "$ZSH/lib/git.zsh"
source "$ZSH/plugins/extract/extract.plugin.zsh"
source "$ZSH/plugins/git/git.plugin.zsh"

# prompt and history integration
source "$ZSH/custom/plugins/starship/starship.plugin.zsh"
source "$ZSH/custom/plugins/atuin/atuin.plugin.zsh"

# User definitions take precedence over framework aliases and functions.
source "$XDG_CONFIG_HOME/zsh/aliases.zsh"
source "$XDG_CONFIG_HOME/zsh/functions.zsh"
source "$XDG_CONFIG_HOME/zsh/git.zsh"

# Autosuggestions follow Atuin and user-defined widgets.
source "$ZSH/custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh"

# Syntax highlighting must be loaded after all custom widgets.
source "$ZSH/custom/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh"
