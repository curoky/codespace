export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_RUNTIME_DIR="$XDG_CACHE_HOME/runtime"
export TMPDIR="$XDG_CACHE_HOME/tmp"

typeset -U path PATH
source "$HOME/.config/codespace/app.sh"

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

# homebrew
eval "$(/opt/homebrew/bin/brew shellenv)"

# nix
if [[ -r /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh ]]; then
  source /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
fi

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
