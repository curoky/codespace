# environment
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_RUNTIME_DIR="$XDG_CACHE_HOME/runtime"
export TMPDIR="$XDG_CACHE_HOME/tmp"

typeset -U path PATH
source "$HOME/workspace/codespace/platform/container/workspace/rootfs/etc/profile.d/app.sh"

# Shell settings precede plugins and user overrides.
ZSH="$HOME/.local/store/zsh-plugins/share/oh-my-zsh"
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

# homebrew
eval "$(/opt/homebrew/bin/brew shellenv)"

# nix
if [[ -r /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]]; then
  source /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
fi

# history
source "$ZSH/lib/history.zsh"
setopt HIST_FIND_NO_DUPS HIST_SAVE_NO_DUPS

# completions
typeset -U fpath FPATH
fpath=(
  "$HOME/workspace/codespace/platform/container/workspace/rootfs/home/x/.local/share/zsh/site-functions"
  "$RUSTUP_HOME/toolchains/1.100.0-aarch64-apple-darwin/share/zsh/site-functions"
  "$ZSH/custom/plugins/zsh-completions/src"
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
source "$HOME/workspace/codespace/platform/container/workspace/rootfs/home/x/.config/zsh/aliases.zsh"
source "$HOME/workspace/codespace/platform/container/workspace/rootfs/home/x/.config/zsh/functions.zsh"
source "$HOME/workspace/codespace/platform/container/workspace/rootfs/home/x/.config/zsh/git.zsh"

# Autosuggestions follow Atuin and user-defined widgets.
source "$ZSH/custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh"

# Syntax highlighting must be loaded after all custom widgets.
source "$ZSH/custom/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh"
