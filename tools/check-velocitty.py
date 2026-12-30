"""Velocitty + Bash без Enter. Отдельный скрытый профиль AWL, X11 или Cinnamon Wayland."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
apps = runpy.run_path(str(TOOLS / "check-apps.py"))
desktop = apps["X"]
need = desktop["require"]
wait = desktop["wait_until"]

# Only this temporary test rcfile reports the synthetic, unsubmitted line.
RC = r"""
source "$TEST_INTEGRATION" || exit 1
[[ ! -v HISTFILE && :$SHELLOPTS: != *:history:* && $HISTSIZE == 0 ]] || exit 1
# Verify both prompt guards without submitting any command.
for prompt in "$PS0" "$PS2"; do
    _lst_at_prompt=1
    : "${prompt@P}"
    [[ $_lst_at_prompt == 0 ]] || exit 1
done
capture() {
    printf '%s\t%s\t%s\n' "$READLINE_POINT" "$_lst_focus" "$READLINE_LINE" > "$TEST_RESULT"
    [[ $1 == keep ]] && return 0
    READLINE_LINE=
    READLINE_POINT=0
    _lst_early_prefix=
}
bind -x '"\C-g":capture' || exit 1
bind -x '"\C-t":capture keep' || exit 1
printf '%s\n' "$BASHPID" "$HOME" "$GDK_BACKEND" "$XDG_SESSION_TYPE" "$LAYOUT_SWITCHER_BIN" > "$TEST_READY"
"""


def exercise(k, cli, ready, result, mode, binary, env, shell, keyboard_factory):
    wait(lambda: ready.is_file() and k.focused(), "фокус Velocitty и загрузка Bash")
    pid, *profile = ready.read_text().splitlines()
    proc = Path("/proc") / str(int(pid))
    need((proc / "exe").resolve() == Path("/bin/bash").resolve()
         and profile == [str(Path.home()), mode, mode, str(binary)],
         "Не подтверждены Bash, временный профиль, сессия или сборка")
    print("Velocitty", mode, "Bash", pid, flush=True)

    def send(codes, ctrl=False, *, fast=False):
        need(not {36, 104}.intersection(codes) and not (ctrl and {44, 58}.intersection(codes)),
             "Отправка строки запрещена")
        k.type(codes, [37] if ctrl else [], fast=fast)

    def snapshot(label, expected, language, point=None):
        wait(lambda: k.source() == language, label + " / раскладка")
        time.sleep(.25)
        send([28 if label in ("W1", "перед отменой") else 42], ctrl=True)  # Keep W1 for W2. Never Enter.
        wait(lambda: result.exists() and result.read_bytes().endswith(b"\n"), label + " / Ctrl+G")
        cursor, focus, text = result.read_text().removesuffix("\n").split("\t", 2)
        result.unlink()
        actual = (text, int(cursor), k.source(), focus)
        target = (expected, len(expected) if point is None else point, language, "1")
        print(label, actual, flush=True)
        need(actual == target, f"{label} / ожидалось {target!r}, получено {actual!r}")

    def command(code):
        send([53, code], ctrl=True)
        time.sleep(.25)

    def switch_focus():
        target = Path.cwd() / "layout-test-other.txt"
        target.touch(exist_ok=False)
        trace = Path("other.log")
        with apps["launched"](["xed", "--standalone", target], env, trace) as other:
            window = keyboard_factory(other, shell, trace)
            try:
                wait(lambda: window.focused() and not k.focused(), "переход в другое окно")
                time.sleep(.25)
            finally:
                if hasattr(window, "x"):
                    window.x.XCloseDisplay(window.display)
        wait(k.focused, "возврат в Velocitty")
        time.sleep(.2)

    word = apps["GHBDTN"]
    k.prepare(0)
    if hasattr(k, "x") and not k.compositor:
        apps["interrupt_early"](k)
        snapshot("прерывание", "ghbdtn", "us")
    apps["early_word"](k, snapshot)
    k.prepare(0)
    send(word)
    wait(lambda: k.source() == "ru", "ранняя замена перед отменой")
    time.sleep(.2)
    send([65])
    command(30)
    snapshot("отмена ранней замены с пробелом", "ghbdtn ", "us")
    for group, keys, lang, expected, following in (
            (0, word, "ru", "привет ", "ы"),
            (1, apps["HELLO"], "us", "hello ", "s")):
        k.prepare(group)
        send(keys + [65])
        wait(lambda: k.source() == lang, "смена языка перед следующей клавишей")
        time.sleep(.12)
        send([39])  # Physical S. Nested Cinnamon receives the outer Xvfb keymap.
        if k.compositor:
            following = ("s", "ы")[group]
        snapshot("авто", expected + following, lang)

    k.prepare(0)
    send(word)
    command(25)  # Ctrl+X, Ctrl+W
    snapshot("слово", "привет", "ru")
    k.prepare(0)
    send(word)
    command(25)
    wait(lambda: k.source() == "ru", "ручное исправление перед отменой")
    # The compositor reports RU before the shell has received the reply.
    # Inspect the actual line before sending a second command.
    snapshot("перед отменой", "привет", "ru")
    command(30)  # Ctrl+X, Ctrl+U
    snapshot("отмена слова", "ghbdtn", "us")
    send(word + [22, 57, 65], fast=True)
    wait(lambda: k.source() == "ru", "быстрое исправление перед отменой")
    time.sleep(.25)
    command(30)
    snapshot("быстрый ввод, удаление и отмена", "ghbdtn ", "us")

    # Two words between a prefix and suffix. Mark the right edge, move left.
    cli("set", "auto", "false")
    send([38, 65] + word + [65] + word + [65, 56, 113, 113])
    command(56)  # Ctrl+X, Ctrl+B
    send([113] * 13)
    command(27)  # Ctrl+X, Ctrl+R
    snapshot("диапазон", "a привет привет b", "ru", point=15)
    k.prepare(0)
    send(word)
    command(56)
    send([38], ctrl=True)  # Ctrl+A
    command(27)
    wait(lambda: k.source() == "ru", "смена языка перед отменой диапазона")
    command(30)
    snapshot("отмена диапазона", "ghbdtn", "us", point=0)
    send(word)
    command(56)
    send([22, 39])
    send([38], ctrl=True)
    command(27)
    snapshot("изменение после метки", "ghbdts", "us", point=0)
    cli("set", "auto", "true")
    k.prepare(1)
    send([48])  # э would map to a shell quote.
    command(25)
    snapshot("опасный результат", "э", "ru")
    k.prepare(0)
    send([48] + word + [48, 65])
    snapshot("кавычки", "'ghbdtn' ", "us")
    send(word + [113, 65])
    snapshot("внутри слова", "ghbdt n", "us", point=6)
    send(word + [65])
    wait(lambda: k.source() == "ru", "исправление перед дополнительным вводом")
    time.sleep(.25)
    send([39])
    command(30)
    snapshot("отмена после ввода", "привет " + ("s" if k.compositor else "ы"), "ru")

    k.prepare(0)
    send(word)
    command(25)
    wait(lambda: k.source() == "ru", "смена языка перед уходом из окна")
    switch_focus()
    command(30)
    snapshot("отмена после потери фокуса", "привет", "ru")

    k.prepare(0)
    need("Пауза" in cli("pause"), "Не удалось приостановить")
    send(word + [65])
    snapshot("пауза", "ghbdtn ", "us")
    cli("resume")
    send(word)
    command(25)
    wait(lambda: k.source() == "ru", "смена языка перед паузой")
    time.sleep(.2)
    cli("pause")
    cli("resume")
    command(30)
    snapshot("устаревшая отмена", "привет", "ru")
    k.prepare(0)
    cli("put", "exceptions", "velocitty", "all")
    send(word)
    command(25)
    send([65])
    snapshot("исключение", "ghbdtn ", "us")
    cli("remove", "exceptions", "velocitty")
    cli("put", "exceptions", "title:private", "auto")
    send(word + [65])
    snapshot("неизвестный заголовок", "ghbdtn ", "us")
    cli("remove", "exceptions", "title:private")
    cli("stop")
    send(word)
    command(25)
    send([65])
    snapshot("остановка", "ghbdtn ", "us")
    need(not (Path.home() / ".bash_history").exists(), "Создана история Bash")


def probe(args):
    runtime = desktop["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(desktop["cinnamon_desktop"](runtime))
        else:
            for kind in ("session", "system"):
                stack.enter_context(desktop["private_bus"](runtime, kind))
        run_test(args.binary, runtime, shell, apps["Keyboard"])


def run_test(binary: Path, runtime: Path, shell, keyboard_factory):
    """Run only inside an already isolated AWL workspace or disposable guest."""
    mode = "wayland" if shell else "x11"
    env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode, LC_ALL="C.UTF-8")
    if shell:
        env.pop("DISPLAY", None)
        env.update(WAYLAND_DISPLAY="wayland-0")

    def cli(*cmd):
        return sp.check_output([binary, *cmd], env=env, text=True, timeout=6).strip()

    rc = runtime / "bashrc"
    rc.write_text(RC)
    ready, result, trace = runtime / "ready", runtime / "result", runtime / "client.log"
    integration = binary.resolve().parent / "integrations/terminal.bash"
    if not integration.exists() and integration.parent.parent.name in ("debug", "release"):
        integration = TOOLS.parent / "src/integrations/terminal.bash"
    need(integration.is_file(), "Нет rcfile для Velocitty")
    command = ["velocitty", "--new-window", "--title", apps["MARK"], "--", "/usr/bin/env", "-u", "BASH_ENV",
               "INPUTRC=/dev/null", "HISTFILE=/dev/null", f"LAYOUT_SWITCHER_BIN={binary}",
               f"TEST_READY={ready}", f"TEST_RESULT={result}", f"TEST_INTEGRATION={integration}",
               "/bin/bash", "--noprofile", "--rcfile", rc, "-i"]
    need(cli("status") == "Остановлен", "Профиль занят")
    try:
        cli("set", "notifications", "false")
        print(cli("start", "--headless"), flush=True)
        client_env = dict(env, WAYLAND_DEBUG="client") if shell else env
        with apps["launched"](command, client_env, trace) as app:
            keyboard = keyboard_factory(app, shell, trace)
            try:
                exercise(keyboard, cli, ready, result, mode, binary, client_env, shell, keyboard_factory)
            finally:
                if hasattr(keyboard, "x"):
                    keyboard.x.XCloseDisplay(keyboard.display)
    finally:
        if cli("status") != "Остановлен":
            cli("stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    need(args.binary.is_absolute() and args.binary.is_file() and os.access(args.binary, os.X_OK),
         "Нужен абсолютный путь к программе")
    if args.workspace:
        return probe(args)
    with tempfile.TemporaryDirectory(prefix="layout-velocitty-") as tmp:
        desktop["isolated"](Path(tmp).resolve(), args.binary, args.cinnamon, script=__file__, timeout=70)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
