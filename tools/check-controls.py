"""Сверить фокус и значения GTK в установленном пакете на двух темах X11."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess as sp
import sys
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
X = runpy.run_path(str(TOOLS / "check-editor.py"))
need, wait = X["require"], X["wait_until"]

# An observer loaded by this one process through GTK's module API.
# It only reads the focused control of our test window, never sends events.
OBSERVER = r"""
#include <stdio.h>
#include <string.h>
typedef void *P;
typedef const char *S;
typedef struct L { P data; struct L *next, *prev; } L;
extern unsigned g_timeout_add(unsigned, int (*)(P), P);
extern L *gtk_window_list_toplevels(void), *gtk_container_get_children(P);
extern void g_list_free(L*), g_free(P);
extern int gtk_window_is_active(P), gtk_switch_get_active(P), gtk_widget_get_mapped(P);
extern P gtk_window_get_focus(P), gtk_widget_get_parent(P);
extern S gtk_window_get_title(P), g_type_name_from_instance(P), gtk_entry_get_text(P);
extern S gtk_combo_box_get_active_id(P), gtk_stack_get_visible_child_name(P), gtk_label_get_text(P);
extern char *gtk_widget_get_tooltip_text(P);
static int is(P w, S kind) {return !strcmp(g_type_name_from_instance(w),kind);}
static S label(P w) {
    if(is(w,"GtkLabel")) return gtk_label_get_text(w);
    if(!is(w,"GtkBox") && !is(w,"GtkButton")) return NULL;
    L *l=gtk_container_get_children(w);
    S text=NULL;
    for(L *i=l; i && !text; i=i->next) text=label(i->data);
    g_list_free(l);
    return text;
}
static int observe(P unused) {
    L *windows=gtk_window_list_toplevels();
    for(L *i=windows; i; i=i->next) {
        P w=i->data;
        S name=gtk_window_get_title(w);
        if(!name || strcmp(name,"Layout Switcher") || !gtk_window_is_active(w)) continue;
        P focus=gtk_window_get_focus(w);
        if(!focus || !gtk_widget_get_mapped(focus)) continue;
        P field=focus;
        S page=NULL;
        for(P parent=focus; parent; parent=gtk_widget_get_parent(parent)) {
            if(is(parent,"GtkStack")) page=gtk_stack_get_visible_child_name(parent);
            if(is(parent,"GtkComboBoxText")) field=parent;
        }
        char *title=gtk_widget_get_tooltip_text(field);
        S value=label(field);
        if(is(field,"GtkComboBoxText")) value=gtk_combo_box_get_active_id(field);
        if(is(field,"GtkSwitch")) value=gtk_switch_get_active(field)?"true":"false";
        if(is(field,"GtkEntry")) value=gtk_entry_get_text(field);
        printf("%s\t%s\t%s\t%s\n",page?page:"nav",g_type_name_from_instance(field),
               title?title:"",value?value:"");
        fflush(stdout);
        g_free(title);
    }
    g_list_free(windows);
    return 1;
}
void gtk_module_init(int *argc, char ***argv) {g_timeout_add(20,observe,NULL);}
"""

PAGES = dict(home="Обзор", settings="Настройки", lists="Правила и клавиши", indicator="Индикация",
             sounds="Звуки", search="Поиск", privacy="Приватность", profile="Профиль")


def examples(cli):
    rows = (TOOLS.parent / "docs/settings.md").read_text().splitlines()
    fields, lists = {}, {}
    for spec in cli("keys").splitlines():
        key, kind, title = spec.split("\t")
        query, command = ("list", "put") if kind == "list" else ("get", "set")
        [row] = [r for r in rows if r.startswith("| ") and f"`{query} {key}`" in r]
        need(title in row, "Нет подписи " + title)
        example = re.search(rf"`({command} {re.escape(key)} [^`]+)`", row)
        need(example, "Нет примера " + key)
        args = shlex.split(example[1])
        need(args[:2] == [command, key] and len(args) == (4 if kind == "list" else 3),
             "Неверный пример " + key)
        cli(*args)
        if kind == "list":
            lists[key] = args[2:]
        else:
            need(title not in fields, "Повтор подписи " + title)
            fields[title] = (row.split("|")[1].split(" → ")[0].strip(), key, args[2])
    return fields, lists


def test(cli, process, fields, lists):
    out = process.stdout
    os.set_blocking(out.fileno(), False)

    def focus():
        for _ in range(40):
            lines = out.readlines()
            if lines:
                data = lines[-1].decode().rstrip("\n").split("\t")
                if len(data) == 4:
                    return data
            time.sleep(.025)
        raise RuntimeError("Нет фокуса GTK")

    def active():
        wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
        if not wid.isdigit() or process.poll() is not None:
            return False
        props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
        return f" = {process.pid}\n" in props and '"Layout Switcher"' in props

    def key(code):
        need(active(), "Не подтверждено окно")
        sp.run(["xdotool", "key", "--delay", "12", code], check=True, timeout=2)
        time.sleep(.07 if code != "Tab" else .035)
        return focus()

    def seek(predicate, name):
        for _ in range(80):
            state = focus()
            if predicate(*state):
                return state
            key("Tab")
        raise RuntimeError("Нет перехода к " + name)

    wait(active, "окно")
    for title, (_, option, value) in fields.items():
        need(cli("get", option) == value, "Иное значение " + title)
    for name, (entry, value) in lists.items():
        need(json.loads(cli("list", name))[entry] == value, "Иной список " + name)
    for page, section in PAGES.items():
        seek(lambda p, kind, title, value: p == "nav" and value == section, section)
        key("space")
        if page == "lists":
            seek(lambda p, kind, title, value: p == page and value in lists, section)
            seen = set()
            for n in range(len(lists)):
                if n:
                    key("Down")
                list_id = focus()[-1]
                need(list_id in lists and list_id not in seen, "Иной список " + list_id)
                seen.add(list_id)
                key("Tab")
                key("Down")
                a = key("Tab")
                b = key("Tab")
                need([a[-1], b[-1]] == lists[list_id], f"Нет записи {list_id} {a} {b}")
                for _ in range(3):
                    key("shift+Tab")
            print(section, len(seen), flush=True)
            continue
        required = {k: v for k, v in fields.items() if v[0] == section}
        seen = set()
        for _ in range(80):
            p, kind, title, value = key("Tab")
            if p == page and kind in ("GtkEntry", "GtkSwitch", "GtkComboBoxText") and title in required:
                need(value == required[title][2], "Иное значение в окне " + title)
                seen.add(title)
                if len(seen) == len(required):
                    break
        need(seen and seen == required.keys(), f"Не достигнуты {required.keys()-seen}")
        print(section, len(seen), flush=True)


def probe(bundle, workspace):
    runtime = X["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", GSETTINGS_BACKEND="memory")
    observer = Path.cwd() / "observe.so"
    sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", observer, "-l:libgtk-3.so.0"],
           input=OBSERVER, text=True, timeout=12, check=True)
    with X["private_bus"](runtime, "session"), X["private_bus"](runtime, "system"):
        binary = Path.home() / ".local/bin/layout-switcher"

        def cli(*args):
            return sp.check_output([binary, *args], timeout=6, text=True).rstrip("\n")

        def setup(action):
            sp.run([sys.executable, "-B", bundle / "install.py", action], timeout=10, check=True)

        setup("install")
        try:
            fields, lists = examples(cli)
            for theme, scale in (("Mint-Y", "1.0"), ("Mint-Y-Dark", "1.25")):
                print(theme, scale, flush=True)
                env = dict(os.environ, GTK_MODULES=str(observer), GTK_THEME=theme, GDK_DPI_SCALE=scale)
                with X["process"]([binary, "--serve"], env=env, stdout=sp.PIPE) as process:
                    wait(lambda: f"PID {process.pid}" in cli("status"), "запуск")
                    cli("show")
                    test(cli, process, fields, lists)
                    cli("stop")
                    need(process.wait(timeout=4) == 0, "Ошибка выхода")
        finally:
            setup("purge")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        return probe(args.archive, args.workspace)
    with tempfile.TemporaryDirectory(prefix="layout-controls-") as tmp:
        root = Path(tmp).resolve()
        bundle = runpy.run_path(str(TOOLS / "check-install.py"))["unpack"](args.archive.resolve(), root)
        work = root / "session"
        work.mkdir(mode=0o700)
        X["isolated"](work, bundle, False, script=__file__, timeout=120)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
