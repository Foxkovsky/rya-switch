# Optional Bash Readline integration. This changes only the current interactive shell.
if [[ $- != *i* || ! -t 0 ]]; then
    printf '%s\n' 'Нужен интерактивный Bash.' >&2
    return 1
fi
_layout_switcher_readline_space() {
    local result
    local left=${READLINE_LINE:0:READLINE_POINT} right=${READLINE_LINE:READLINE_POINT}
    # Never submit the line or interpret output as shell code. Only an isolated
    # alphabetic word at the start of the prompt is eligible for correction.
    if [[ -z $right && -n $left && ${#left} -le 96 && $left != *[[:space:]]* ]]; then
        if result=$(printf '%s' "$left" | command layout-switcher --readline 2>/dev/null) && [[ -n $result ]]; then
            left=$result
        fi
    fi
    READLINE_LINE="$left $right"
    READLINE_POINT=$((${#left} + 1))
}
bind -x '" ":_layout_switcher_readline_space'
