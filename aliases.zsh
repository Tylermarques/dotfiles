alias v='nvim'
alias v-config='nvim ~/.config/astronvim/lua/user/init.lua'
alias tx="tmuxinator ls | tail -n +2 | awk '{OFS=\"\n\";\$1=\$1}1' | fzf | xargs tmuxinator start \$1"
alias k='kubectl'
alias tv='tidy-viewer'
# Add an "alert" alias for long running commands.  Use like so:
#   sleep 10; alert
alias alert='notify-send --urgency=low -i "$([ $? = 0 ] && echo terminal || echo error)" "$(history|tail -n1|sed -e '\''s/^\s*[0-9]\+\s*//;s/[;&|]\s*alert$//'\'')" && paplay /usr/share/sounds/gnome/default/alerts/glass.ogg'
alias weather='curl "wttr.in/YTZ?m"'
alias pdb='python3 -m pdb'
# The below only works on my linux pc, as it uses restic to backup to backblaze
alias backup-status='restic -r b2:tpc-backup:/ snapshots --password-file ~/.restic/restic_pass'
alias heather-temp='ipmitool -I lanplus -H 192.168.0.120 -U root -P $(bw get password 423c8535-306e-43c3-927a-afaa014ef6d2) sdr type temperature'

heather-fan-speed() {
  if [ -n "$1" ]
  then

    hex_num=$(echo "obase=16; ibase=10; $1:u" | bc)
    ipmitool -I lanplus -H 192.168.0.120 -U $(bw get username 423c8535-306e-43c3-927a-afaa014ef6d2) -P $(bw get password 423c8535-306e-43c3-927a-afaa014ef6d2) raw 0x30 0x30 0x02 0xff 0x$hex_num
  else
    echo "Need to provide a number between 0 and 100"
  fi
}

alias bathelp='bat --plain --language=help'
help() {
    "$@" --help 2>&1 | bathelp
}

alias cat='bat'
alias music='ncmpcpp'
alias ha='hass-cli'
alias bw-login='export BW_SESSION="$(bw unlock --raw)"'
# Unlock Bitwarden only when the current session is missing or expired
bw-ensure() {
    bw unlock --check &>/dev/null && return 0
    local session
    # A logged-out vault cannot be unlocked; log in instead (asks for email,
    # master password and 2FA). A locked vault asks for the master password.
    if bw status 2>/dev/null | grep -q '"status":"unauthenticated"'; then
        session="$(bw login --raw)"
    else
        session="$(bw unlock --raw)"
    fi
    if [ $? -ne 0 ] || [ -z "$session" ] \
        || ! BW_SESSION="$session" bw unlock --check &>/dev/null; then
        unset BW_SESSION
        echo "bw-ensure: Bitwarden login/unlock failed" >&2
        return 1
    fi
    export BW_SESSION="$session"
}

# Music searches for mpd
alias album='mpc list album | fzf -m | while read album; do mpc searchadd album "$album"; done'

alias artist='mpc list artist | fzf -m | while read artist; do mpc searchadd artist "$artist"; done'
alias song='mpc search title "" | fzf -m | mpc add'
alias tw='taskwarrior-tui'
alias install='sudo pacman -Sy && sudo pacman -S'
alias td='todoist-cli'
alias dc='docker compose'
alias install='sudo pacman -S'
alias cd='z'
alias sv='source .venv/bin/activate'
alias susys='sudo systemctl'
alias music='rmpc'
alias ai='opencode'
alias get-size="sudo du -B1 -d0 ./* | sort -nr | numfmt --to=iec --suffix=B --padding=7 | sed 's/ / /g'"
# Bring up a wg-quick VPN; BW_SESSION passes through sudo so PostUp can read
# the private key from Bitwarden (see the conf files)
wg-up() {
    bw-ensure || return 1
    sudo resolvconf -u && sudo --preserve-env=BW_SESSION wg-quick up "$1"
}
# Tearing down needs no Bitwarden session; the key is already in the interface
wg-down() {
    sudo wg-quick down "$1"
}
alias wg-dev-up='wg-up /home/tyler/dotfiles/wireguard/gsl-dev.conf'
alias wg-dev-down='wg-down /home/tyler/dotfiles/wireguard/gsl-dev.conf'
alias wg-prod-up='wg-up /home/tyler/dotfiles/wireguard/gsl-prod.conf'
alias wg-prod-down='wg-down /home/tyler/dotfiles/wireguard/gsl-prod.conf'
