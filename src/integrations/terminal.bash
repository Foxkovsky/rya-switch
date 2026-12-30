# Private --rcfile for an opt-in, interactive Velocitty window.
set +o history
set +H
unset HISTFILE WAYLAND_DEBUG
HISTSIZE=0
if [[ $- != *i* || ! -t 0 || ! -t 1 || $LAYOUT_SWITCHER_BIN != /* || ! -x $LAYOUT_SWITCHER_BIN ]]; then
    printf '%s\n' 'Для интеграции нужен интерактивный Bash и абсолютный путь к Layout Switcher.' >&2
    return 1
fi

# Only the selected letters (never the entire command as context) cross stdin.
# Use isolated Python for JSON. No shell code, command arguments or environment
# variables are constructed from either the input text or the response.
_lst_call() {
    _lst_reply=()
    mapfile -d '' -t _lst_reply < <(
        printf '%s' "$2" | /usr/bin/python3 -I -S -B -c '
import json, re, subprocess, sys
binary, action, source, layout, epoch = sys.argv[1:]
value = sys.stdin.read()
letters = r"[A-Za-zА-Яа-яЁё ]+" if action == "selection" else r"[A-Za-zА-Яа-яЁё]+"
if action == "switch":
    data = dict(source=source, layout=layout, epoch=epoch)
elif action == "check":
    data = {}
elif re.fullmatch(letters, value):
    data = dict(text=value)
else:
    sys.exit(1)
p = subprocess.run([binary, "bridge", "velocitty", action], input=json.dumps(data),
                   text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                   check=True, timeout=1)
reply = json.loads(p.stdout)
if reply.get("ok") is not True:
    sys.exit(1)
text, src, dst, session = (reply[key] for key in ("text", "source", "layout", "epoch"))
if src not in ("EN", "RU") or dst not in ("EN", "RU") or not re.fullmatch(r"on [0-9]+-[0-9]+", session):
    sys.exit(1)
if value and (value == text or not re.fullmatch(letters, text) or len(text) > 1024):
    sys.exit(1)
sys.stdout.write("\0".join((text, src, dst, session)) + "\0")
' "$LAYOUT_SWITCHER_BIN" "$1" "${3-}" "${4-}" "${5-}" 2>/dev/null
    )
    (( ${#_lst_reply[@]} == 4 ))
}

_lst_clear() {
    _lst_mark=
    _lst_mark_digest=
    _lst_undo=()
}

_lst_prompt() {
    _lst_clear
    _lst_early_prefix=
    _lst_at_prompt=1
    _lst_focus=1
    printf '\e[?1004h'
}

_lst_blur() {
    _lst_focus=0
    _lst_early_prefix=
    _lst_clear
}

_lst_ready() {
    # Never commit over another queued key, a pending VTE FocusOut or EOF.
    [[ $_lst_at_prompt == 1 && $_lst_focus == 1 && -t 0 && -t 1 ]] &&
        shopt -q promptvars && ! read -r -t 0
}

_lst_digest() {
    printf '%s' "$READLINE_LINE" | /usr/bin/sha256sum 2>/dev/null
}

_lst_mark_here() {
    _lst_clear
    _lst_ready && [[ ${#READLINE_LINE} -le 1024 && $READLINE_LINE != *[![:alpha:]\ ]* ]] || return 0
    _lst_mark_digest=$(_lst_digest) || return 0
    _lst_mark=$READLINE_POINT
}

_lst_early() {
    # Readline inserted the literal letter. Never forward a command argument,
    # a pasted line or the contents of a nested read -e prompt.
    [[ $_lst_at_prompt == 1 && $_lst_focus == 1 && $READLINE_POINT == ${#READLINE_LINE} &&
       $READLINE_LINE =~ ^[bcdfghjklmnpqrstvwxz]{6,48}$ ]] || return 0
    _lst_convert early
}

_lst_convert() {
    local mode=$1 mark=$_lst_mark left=${READLINE_LINE:0:READLINE_POINT}
    local right=${READLINE_LINE:READLINE_POINT} start end=$READLINE_POINT token
    local suffix= replacement source layout epoch point digest=$_lst_mark_digest
    local -a _lst_reply prior=("${_lst_undo[@]}")
    _lst_clear
    if [[ $mode == auto ]]; then
        suffix=' '
        # Preserve normal Space even if any subsequent guard fails.
        READLINE_LINE="$left $right"
        READLINE_POINT=$(($end + 1))
        [[ -z $right ]] || return 0
        if [[ -n $_lst_early_prefix && $left == "$_lst_early_prefix" && ${#prior[@]} == 9 ]]; then
            # The first literal space belongs to the confirmed early edit.
            prior[0]=$(_lst_digest) || return 0
            prior[1]=$READLINE_POINT
            prior[2]=$((prior[2] + 1))
            _lst_undo=("${prior[@]}")
            return 0
        fi
        if [[ $left == *' '* ]]; then
            # Only continue the same simple phrase after our own early edit.
            [[ -n $_lst_early_prefix && ${left% *} == "$_lst_early_prefix" ]] || return 0
            _lst_early_prefix=
        fi
    fi
    # Ignore assignments, quoting, punctuation, escaped or multiline input.
    _lst_ready || return 0
    [[ ${#READLINE_LINE} -le 1024 && $READLINE_LINE != *[![:alpha:]\ ]* ]] || return 0
    if [[ $mode == selection ]]; then
        [[ -n $mark && $mark -ne $end && $mark -le ${#READLINE_LINE} &&
           -n $digest && $(_lst_digest) == "$digest" ]] || return 0
        start=$mark
        if (( start > end )); then start=$end; end=$mark; fi
        token=${READLINE_LINE:start:end-start}
        right=${READLINE_LINE:end}
    else
        [[ -z $right || $right == ' '* ]] || return 0
        token=${left##* }
        [[ -n $token && ${#token} -le 128 ]] || return 0
        start=$((end - ${#token}))
    fi
    point=$READLINE_POINT
    _lst_call "$mode" "$token" || return 0
    replacement=${_lst_reply[0]} source=${_lst_reply[1]} layout=${_lst_reply[2]} epoch=${_lst_reply[3]}
    if [[ $mode == early ]]; then
        # A queued separator, edit or focus event wins over an unfinished word.
        /usr/bin/sleep .2 || return 0
    fi
    _lst_ready && _lst_call switch '' "$source" "$layout" "$epoch" || return 0
    _lst_ready || return 0
    READLINE_LINE="${READLINE_LINE:0:start}$replacement$suffix$right"
    READLINE_POINT=$((start + ${#replacement} + ${#suffix}))
    if [[ $mode == early ]] && ! type -t -- "$replacement" >/dev/null; then
        _lst_early_prefix=$replacement
    fi
    digest=$(_lst_digest) || return 0
    # Keep one original fragment in memory. Only the checksum covers its context.
    _lst_undo=("$digest" "$READLINE_POINT" "$point" "$start" "${#replacement}"
               "$token" "$source" "$layout" "$epoch")
}

_lst_revert() {
    local -a undo=("${_lst_undo[@]}") _lst_reply
    _lst_clear
    _lst_early_prefix=
    (( ${#undo[@]} == 9 )) || return 0
    _lst_ready || return 0
    [[ $READLINE_POINT == "${undo[1]}" && $(_lst_digest) == "${undo[0]}" ]] || return 0
    _lst_call check '' || return 0
    [[ ${_lst_reply[1]} == "${undo[7]}" && ${_lst_reply[3]} == "${undo[8]}" ]] || return 0
    _lst_ready && _lst_call switch '' "${undo[7]}" "${undo[6]}" "${undo[8]}" || return 0
    local start=${undo[3]} count=${undo[4]}
    READLINE_LINE="${READLINE_LINE:0:start}${undo[5]}${READLINE_LINE:start+count}"
    READLINE_POINT=${undo[2]}
}

# PS0 expands after the line is accepted, before even a shell builtin runs.
# This zero-length slice clears the flag in Bash itself (no command substitution).
# In particular a command using "read -e" must not send its input to the bridge.
PROMPT_COMMAND=_lst_prompt
_lst_empty=
PS0=$'\e[?1004l${_lst_empty:(_lst_at_prompt=0):0}'
# Continuation lines can be inside an open quote or a here-document.
PS2='${_lst_empty:(_lst_at_prompt=0):0}> '
trap 'printf "\e[?1004l"' EXIT
bind 'set editing-mode emacs'
bind 'set enable-bracketed-paste on'
bind -x '"\e[I":_lst_focus=1'
bind -x '"\e[O":_lst_blur'
bind -x '"\C-x\C-q":_lst_early'
# Literal insertion stays with Readline, including bracketed paste. Only
# consonants can finish a high-confidence, vowel-free first word.
for _lst_ch in b c d f g h j k l m n p q r s t v w x z; do
    bind "\"$_lst_ch\":\"\\C-v$_lst_ch\\C-x\\C-q\""
done
unset _lst_ch
bind -x '" ":_lst_convert auto'
bind -x '"\C-x\C-w":_lst_convert word'
bind -x '"\C-x\C-b":_lst_mark_here'
bind -x '"\C-x\C-r":_lst_convert selection'
bind -x '"\C-x\C-u":_lst_revert'
