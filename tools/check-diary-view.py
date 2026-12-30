"""Дневник GTK в закрытом X11-профиле с двумя синтетическими днями.

python3 -B tools/check-diary-view.py "$PWD/target/debug/layout-switcher"
"""
import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time

qa = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need, wait = qa["require"], qa["wait_until"]
TITLE = "Layout Switcher · Дневник"
PASSWORD = "synthetic2026"
ITEMS = ["Yesterday", "Alpha note", "alpha bonus", "alphabet"]
# The observer reports only coordinates and fixed IDs. It never reads an
# entry's value, emits diary text, changes a widget or sends an input event.
CONTROLS = {
    "open": "Открыть", "password": "Пароль просмотра", "reset": "Сбросить дневник…",
    "phrase": "Введите «сброс» или «reset»", "finish": "Сбросить дневник",
    "lock": "Закрыть доступ", "hide": "Скрыть панели", "show": "Показать панели",
    "from": "ГГГГ-ММ-ДД", "to": "По эту дату включительно", "oldest": "Сначала старые",
    "find": "Найти в записях", "word": "Слово целиком", "case": "Учитывать регистр",
    "search": "Показать", "next": "Дальше →", "prev": "← Назад",
    "copy": "Копировать запись", "all": "Копировать найденное", "export": "Экспорт RTF…",
    "path": "Полный путь к новому файлу .rtf", "save": "Сохранить RTF",
    "delete": "Удалить за период…", "confirm": "Удалить записи", "cancel": "Отмена",
    "denied": "Дневник защищён. Проверьте пароль.",
    "invalid": "Для сброса введите «сброс» или «reset».",
    "stale": "Дневник или его защита изменились. Откройте дневник заново.",
    **{f"item{i}": value for i, value in enumerate(ITEMS)},
}
OBSERVER = r"""
#include <stdio.h>
#include <string.h>
typedef void *P;
typedef const char *S;
typedef struct L { P data; struct L *next, *prev; } L;
extern unsigned g_timeout_add(unsigned, int (*)(P), P);
extern L *gtk_window_list_toplevels(void), *gtk_container_get_children(P);
extern void g_list_free(L*);
extern int gtk_window_is_active(P), gtk_widget_get_mapped(P), gtk_widget_is_sensitive(P);
extern int gtk_widget_get_allocated_width(P), gtk_widget_get_allocated_height(P);
extern int gtk_widget_translate_coordinates(P,P,int,int,int*,int*);
extern int gdk_window_get_origin(P,int*,int*), gtk_entry_get_visibility(P);
extern P gtk_widget_get_window(P);
extern S gtk_window_get_title(P), g_type_name_from_instance(P), gtk_label_get_text(P);
extern S gtk_entry_get_placeholder_text(P), gtk_button_get_label(P);
extern unsigned long gtk_container_get_type(void);
extern int g_type_check_instance_is_a(P,unsigned long);
static const S controls[][2] = { TABLE };
static void observe(P w, P window, int x, int y) {
    if (!gtk_widget_get_mapped(w)) return;
    S kind=g_type_name_from_instance(w), name=NULL;
    if (!strcmp(kind,"GtkEntry")) {
        name=gtk_entry_get_placeholder_text(w);
        if (name && !strcmp(name,"Пароль просмотра") && gtk_entry_get_visibility(w)) name=NULL;
    } else if (!strcmp(kind,"GtkButton") || !strcmp(kind,"GtkCheckButton")) {
        name=gtk_button_get_label(w);
    } else if (!strcmp(kind,"GtkLabel")) name=gtk_label_get_text(w);
    if (name) {
        for (int i=0; i<sizeof(controls)/sizeof(*controls); i++) {
            if (strcmp(controls[i][1],name)) continue;
            int a,b;
            if (gtk_widget_translate_coordinates(w,window,gtk_widget_get_allocated_width(w)/2,
                gtk_widget_get_allocated_height(w)/2,&a,&b))
                printf("%s:%d:%d:%d ",controls[i][0],a+x,b+y,gtk_widget_is_sensitive(w));
        }
    } else if (g_type_check_instance_is_a(w,gtk_container_get_type())) {
        L *items=gtk_container_get_children(w);
        for(L *it=items; it; it=it->next) observe(it->data,window,x,y);
        g_list_free(items);
    }
}
static int tick(P unused) {
    L *windows=gtk_window_list_toplevels();
    for(L *i=windows;i;i=i->next) {
        P w=i->data;
        S name=gtk_window_get_title(w);
        if (!name || strcmp(name,"Layout Switcher · Дневник") || !gtk_window_is_active(w)) continue;
        int x,y;
        if (!gdk_window_get_origin(gtk_widget_get_window(w),&x,&y)) continue;
        observe(w,w,x,y);
        puts("");
        fflush(stdout);
    }
    g_list_free(windows);
    return 1;
}
void gtk_module_init(int *argc,char ***argv) {g_timeout_add(40,tick,NULL);}
"""


def seed(folder):
    # Generate a new test-only encrypted diary without changing the system clock.
    now = int(time.time())
    source = "".join(f"{now - (86400 if i == 0 else 0)}\txed\t{i:016x}\t{v}\n"
                     for i, v in enumerate(ITEMS)).encode()
    lib = ctypes.CDLL("libsodium.so.23")
    need(lib.sodium_init() >= 0, "Нет libsodium")
    nonce, key = os.urandom(24), os.urandom(32)
    buf = ctypes.create_string_buffer(len(source) + 16)
    need(lib.crypto_secretbox_easy(buf, source, ctypes.c_ulonglong(len(source)), nonce, key) == 0,
         "Не удалось создать тестовую запись")
    for suffix, data in [("key", key), ("bin", nonce + buf.raw)]:
        with (folder / f"diary.{suffix}").open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
    return datetime.fromtimestamp(now, timezone.utc).date().isoformat()


class Window:
    def __init__(self, process):
        self.process = process
        self.last = {}
        os.set_blocking(process.stdout.fileno(), False)

    def focused(self):
        need(self.process.poll() is None, "Служба завершилась")
        wid = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True).stdout.strip()
        if not wid.isdigit():
            return False
        props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
        return f" = {self.process.pid}\n" in props and f'"{TITLE}"' in props

    def state(self):
        for line in self.process.stdout.readlines():
            if line.endswith(b"\n"):
                self.last = {name: (x, y, active == "1") for name, x, y, active in
                             (p.split(":") for p in line.decode().split())}
        return self.last

    def expect(self, name):
        wait(lambda: self.state().get(name, (0, 0, False))[2] and self.focused(), "виджет " + name)

    def click(self, name):
        self.expect(name)
        x, y, _ = self.last[name]
        sp.run(["xdotool", "mousemove", x, y, "click", "1"], check=True, timeout=3)
        time.sleep(.1)

    def enter(self, name, value):
        self.click(name)
        need(self.focused(), "Изменился фокус окна")
        sp.run(["xdotool", "key", "ctrl+a", "BackSpace"], check=True, timeout=3)
        if value:
            need(self.focused(), "Изменился фокус поля")
            sp.run(["xdotool", "type", "--delay", "8", "--file", "-"], text=True, input=value,
                   check=True, timeout=5)
        time.sleep(.1)


def exercise(window, cli, day, runtime):
    def unlock(password: str = PASSWORD):
        window.enter("password", password)
        window.click("open")
        window.expect("find")

    def copy(name, expected):
        window.click(name)
        result = sp.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, timeout=3)
        need(result.returncode == 0 and result.stdout == expected.encode(), "Копирование " + name)

    def count():
        return json.loads(cli("diary", "status"))["entries"]

    window.enter("password", "incorrect123")
    window.click("open")
    window.expect("denied")
    need(not any(k.startswith("item") for k in window.state()), "Показаны данные при отказе")
    unlock()
    window.expect("item3")
    rotated = "rotated2026pass"
    cli("diary", "password", value=PASSWORD + "\n" + rotated)
    window.expect("password")
    need("item3" not in window.last, "Осталась запись после смены пароля")
    window.enter("password", PASSWORD)
    window.click("open")
    window.expect("denied")
    unlock(rotated)
    window.expect("item3")
    cli("set", "diary-days", "7")
    window.expect("password")
    need("item3" not in window.last, "Осталась запись после изменения срока хранения")
    cli("diary", "password", value=rotated + "\n" + PASSWORD)
    unlock()
    window.expect("item3")
    window.click("hide")
    window.expect("show")
    need("find" not in window.state() and "delete" not in window.last, "Панели не скрыты")
    window.click("show")
    window.click("oldest")
    window.click("search")
    window.expect("item0")
    window.click("next")
    window.expect("item1")
    window.click("prev")
    window.expect("item0")
    window.click("oldest")
    window.enter("find", "alpha")
    window.click("word")
    window.click("case")
    window.click("search")
    window.expect("item2")
    need(not window.state()["next"][2], "Поиск учёл лишние записи")
    copy("copy", ITEMS[2])
    window.click("case")
    window.click("search")
    window.click("next")
    window.expect("item1")
    window.click("word")
    window.click("search")
    window.expect("item3")
    print("Пароль, панели, навигация, поиск и копия записи проверены", flush=True)

    window.enter("find", "")
    window.enter("from", day)
    window.click("search")
    expected = cli("diary", "list", day, value=PASSWORD)
    need(len(expected.splitlines()) == 3 and ITEMS[0] not in expected, "Отбор по дате")
    copy("all", expected)
    output = runtime / "period.rtf"
    window.click("export")
    window.enter("path", str(output))
    window.click("save")
    wait(output.is_file, "экспорт RTF")
    need(output.stat().st_mode & 0o777 == 0o600, "Неверные права RTF")
    sp.run(["libreoffice", "-env:UserInstallation=" + (Path.cwd() / "writer").as_uri(),
            "--headless", "--convert-to", "txt:Text (encoded):UTF8", output], check=True,
           timeout=25, capture_output=True, env=dict(os.environ, SAL_USE_VCLPLUGIN="svp"))
    actual = Path("period.txt").read_text(encoding="utf-8-sig").strip()
    # Writer expands spacing between metadata columns. Preserve the complete
    # payload, compare the ordinal, UTC date/time, source and window separately.
    need([s.split(maxsplit=5) for s in actual.splitlines()] ==
         [s.split(maxsplit=5) for s in expected.splitlines()], "RTF в Writer")
    print("Содержимое периода совпало в CLI, буфере и Writer", flush=True)

    window.click("delete")
    window.click("cancel")
    need(count() == 4, "Удаление без подтверждения")
    window.click("delete")
    cli("diary", "add", value="changed")
    window.expect("password")
    need(count() == 5, "Принято устаревшее подтверждение")
    unlock()
    window.enter("from", day)
    window.enter("to", day)
    window.click("search")
    window.click("delete")
    window.click("confirm")
    window.expect("password")
    need(count() == 1 and cli("diary", "get", "1", value=PASSWORD) == ITEMS[0],
         "Удаление затронуло другой день")
    window.click("reset")
    window.click("finish")
    window.expect("invalid")
    need(count() == 1, "Полный сброс без подтверждения")
    window.enter("phrase", "reset")
    cli("diary", "password", value=PASSWORD + "\n" + rotated)
    window.click("finish")
    window.expect("stale")
    need(count() == 1 and cli("diary", "get", "1", value=rotated) == ITEMS[0],
         "Сброс после смены пароля")
    window.click("cancel")
    window.expect("password")
    window.click("reset")
    window.enter("phrase", "reset")
    window.click("finish")
    window.expect("open")
    status = json.loads(cli("diary", "status"))
    need(not any(status[k] for k in ("enabled", "entries", "protected", "automatic")),
         "Неполный сброс дневника")
    need(cli("history", "get", "1") == "independent", "Изменилась история")
    print("Отмена, устаревшее подтверждение, удаление периода, сброс и независимая история проверены")


def probe(binary, workspace):
    runtime = qa["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                      PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      GSETTINGS_BACKEND="memory", LC_ALL="C.UTF-8")
    observer = Path.cwd() / "observe.so"
    table = ",".join('{"%s","%s"}' % pair for pair in CONTROLS.items())
    sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", observer, "-l:libgtk-3.so.0"],
           input=OBSERVER.replace("TABLE", table), text=True, timeout=12, check=True)

    def cli(*args, value=""):
        result = sp.run([binary, *args], input=value, capture_output=True, text=True, timeout=6)
        need(result.returncode == 0 and not result.stderr, "Ошибка команды " + args[0])
        return result.stdout.rstrip("\n")

    with qa["private_bus"](runtime, "session"), qa["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Профиль занят")
        cli("diary", "enable")
        cli("set", "diary-on-copy", "true")
        cli("diary", "status")
        day = seed(Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher/records")
        cli("diary", "password", value=PASSWORD)
        cli("history", "enable")
        cli("set", "history-persist", "true")
        cli("history", "add", value="independent")
        with qa["process"]([binary, "--serve"], env=dict(os.environ, GTK_MODULES=str(observer)),
                           stdout=sp.PIPE) as service:
            wait(lambda: f"PID {service.pid}" in cli("status"), "служба")
            cli("diary", "view")
            exercise(Window(service), cli, day, runtime)
            cli("stop")
            need(service.wait(timeout=4) == 0, "Служба не остановилась")
        with qa["process"]([binary, "--serve-headless"]) as restarted:
            wait(lambda: f"PID {restarted.pid}" in cli("status"), "повторный запуск")
            status = json.loads(cli("diary", "status"))
            need(not any(status[k] for k in ("enabled", "entries", "protected", "automatic"))
                 and cli("diary", "list") == "" and cli("get", "diary-on-copy") == "false"
                 and cli("history", "get", "1") == "independent", "Проверка после перезапуска")
            cli("stop")
            need(restarted.wait(timeout=4) == 0, "Повторная служба не остановилась")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    need(args.binary.is_absolute() and args.binary.is_file() and os.access(args.binary, os.X_OK),
         "Укажите полный путь к программе")
    if args.workspace:
        return probe(args.binary, args.workspace)
    with tempfile.TemporaryDirectory(prefix="layout-diary-") as tmp:
        qa["isolated"](Path(tmp).resolve(), args.binary, False, script=__file__, timeout=100)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"Проверка прервана. {error}")
