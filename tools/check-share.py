"""Verify the GTK Share action with a private X11 desktop and a fake mail client."""
import argparse
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
desk = runpy.run_path(str(TOOLS / "check-editor.py"))
search = runpy.run_path(str(TOOLS / "check-search.py"))
require, wait = desk["require"], desk["wait_until"]
TITLE = "Поделиться приложением"
ADDRESS = "https://example.org/layout-switcher"


def test(workspace, binary):
    runtime = desk["ensure_desktop"](workspace)
    root = Path.cwd()
    receiver = root / "mail"
    stub = root / "xdg-email"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$TEST_MAIL"\n')
    stub.chmod(0o700)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", GIO_USE_VFS="local",
                      XDG_SESSION_TYPE="x11", GTK_IM_MODULE="simple", TEST_MAIL=str(receiver),
                      PULSE_SERVER=f"unix:{runtime}/none")
    # Observe the actual GTK text, including the read-only preview.
    (root / "bwrap").symlink_to("/usr/bin/bwrap")  # GTK image loader
    source = r"""
#include <stdio.h>
#include <string.h>
typedef void *P;
typedef const char *S;
typedef struct L { P data; struct L *next, *prev; } L;
extern unsigned g_timeout_add(unsigned, int (*)(P), P);
extern L *gtk_window_list_toplevels(void), *gtk_container_get_children(P);
extern void g_list_free(L*);
extern int gtk_window_is_active(P), gtk_widget_get_mapped(P);
extern P gtk_window_get_focus(P), gtk_dialog_get_content_area(P);
extern S gtk_window_get_title(P), g_type_name_from_instance(P), gtk_entry_get_text(P), gtk_label_get_text(P);
extern int g_type_check_instance_is_a(P,unsigned long), gtk_style_context_has_class(P,S);
extern unsigned long gtk_container_get_type(void);
extern P gtk_widget_get_style_context(P);
static void report_notice(P w) {
    if(!gtk_widget_get_mapped(w)) return;
    if(!strcmp(g_type_name_from_instance(w),"GtkLabel") &&
            gtk_style_context_has_class(gtk_widget_get_style_context(w),"notice")) {
        printf("Notice\t%s\n",gtk_label_get_text(w));
        fflush(stdout);
    }
    if(!g_type_check_instance_is_a(w,gtk_container_get_type())) return;
    L *l=gtk_container_get_children(w);
    for(L *i=l; i; i=i->next) report_notice(i->data);
    g_list_free(l);
}
static S link(P w) {
    if(!gtk_widget_get_mapped(w)) return NULL;
    S kind=g_type_name_from_instance(w);
    if(!strcmp(kind,"GtkLabel")) {
        S value=gtk_label_get_text(w);
        return strncmp(value,"https://",8) ? NULL : value;
    }
    if(strcmp(kind,"GtkBox")) return NULL;
    L *l=gtk_container_get_children(w);
    S result=NULL;
    for(L *i=l; i && !result; i=i->next) result=link(i->data);
    g_list_free(l);
    return result;
}
static int observe(P unused) {
    L *list=gtk_window_list_toplevels();
    for(L *i=list; i; i=i->next) {
        P w=i->data;
        S name=gtk_window_get_title(w);
        if(name && !strcmp(name,"Layout Switcher") && gtk_window_is_active(w)) report_notice(w);
        if(!name || strcmp(name,"Поделиться приложением") || !gtk_window_is_active(w)) continue;
        P field=gtk_window_get_focus(w);
        if(!field || !gtk_widget_get_mapped(field)) continue;
        S kind=g_type_name_from_instance(field);
        S value=strcmp(kind,"GtkEntry") ? link(gtk_dialog_get_content_area(w)) : gtk_entry_get_text(field);
        printf("%s\t%s\n", kind, value?value:"");
        fflush(stdout);
    }
    g_list_free(list);
    return 1;
}
void gtk_module_init(int *argc, char ***argv) {g_timeout_add(20, observe, NULL);}
"""
    observer = root / "observer.so"
    sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", observer, "-l:libgtk-3.so.0"],
           input=source, text=True, timeout=12, check=True)
    trace = root / "connections"

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=4).strip()

    def pid():
        match = re.search(r"PID (\d+)", cli("status"))
        return int(match[1]) if match else None

    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        require(cli("status") == "Остановлен", "Нужен отдельный профиль")
        # No fallback to a real system handler, even if the stub is removed.
        cmd = ["/usr/bin/strace", "-qq", "-f", "-s", "0", "-e", "trace=connect", "-o", trace,
               binary, "--serve"]
        env = dict(os.environ, GTK_MODULES=str(observer), PATH=str(root))
        with desk["process"](cmd, env=env, stdout=sp.PIPE) as tracer:
            os.set_blocking(tracer.stdout.fileno(), False)

            def focused():
                return search["active"](service) and sp.check_output(
                    ["xdotool", "getactivewindow", "getwindowname"], text=True).strip() == TITLE

            def press(*keys):
                for key in keys:
                    require(focused(), "Нет фокуса на диалоге")
                    search["press"](service, key)

            def observe(kind, value):
                time.sleep(.2)
                lines = tracer.stdout.readlines()
                require(lines and lines[-1].decode().rstrip("\n").split("\t") == [kind, value],
                        f"Ожидалось поле {kind} со значением {value!r}")

            def notice(text):
                def seen():
                    return any(line.decode().strip().startswith("Notice\t" + text)
                               for line in tracer.stdout.readlines())
                wait(seen, "Сообщение в окне — " + text)

            def preview(address):
                cli("share")
                # Metacity can keep focus on the parent after an IPC request.
                def activate_dialog():
                    ids = sp.run(["xdotool", "search", "--onlyvisible", "--all", "--pid",
                                  str(service), "--name", "^" + TITLE + "$"],
                                 capture_output=True, text=True).stdout.split()
                    if len(ids) != 1:
                        return False
                    sp.run(["xdotool", "windowactivate", ids[0]], check=True, timeout=3)
                    return True

                wait(activate_dialog, "Поиск окна предпросмотра")
                wait(focused, "Окно предпросмотра")
                observe("GtkEntry", "")
                require(focused(), "Фокус покинул тестовый диалог")
                sp.run(["xdotool", "type", "--delay", "8", address], check=True, timeout=4)
                observe("GtkEntry", address)
                press("Tab", "Tab", "space")
                observe("GtkButton" if address == ADDRESS else "GtkEntry", address)

            try:
                wait(pid, "Процесс переключателя")
                service = pid()
                require(Path(f"/proc/{service}/exe").samefile(binary), "Чужой процесс")
                cli("search")
                wait(lambda: search["active"](service), "Поле поиска")
                search["press"](service, "x", "y")
                preview("https://github.com/private/layout-switcher")
                press("Escape")
                preview(ADDRESS)
                press("space")  # Cancel has focus after preview.
                wait(lambda: not focused(), "Отмена")
                preview(ADDRESS)
                require(not receiver.exists(), "Передача до подтверждения")
                press("Tab", "space")
                wait(receiver.exists, "Черновик")
                notice("Ссылка передана почтовой программе.")
                expected = ["--subject", "Layout Switcher", "--body", ADDRESS]
                require(receiver.read_text().splitlines() == expected, "Лишние данные в черновике")
                stub.write_text('#!/bin/sh\nexit 1\n')
                preview(ADDRESS)
                press("Tab", "space")
                notice("Не удалось открыть черновик.")
                stub.write_text('#!/bin/sh\n/bin/sleep 3\nprintf done > "$TEST_MAIL.done"\n')
                preview(ADDRESS)
                press("Tab", "space")
                notice("Обработчик запущен. Результат пока не подтверждён.")
                require(pid() == service, "Медленный обработчик заблокировал службу")
                wait((root / "mail.done").exists, "Ожидание обработчика без принудительной остановки")
                stub.unlink()
                preview(ADDRESS)
                press("Tab", "space")
                wait(lambda: not focused(), "Отказ без почтового клиента")
                notice("Не удалось запустить xdg-email.")
                require(pid() == service and receiver.read_text().splitlines() == expected,
                        "Повторная передача или остановка службы")
            finally:
                if pid():
                    cli("stop")
                tracer.wait(timeout=6)
        require(not re.search(r"sa_family=AF_INET6?\b", trace.read_text()), "Обнаружена сеть")
        print("Пустое поле, отказ для репозитория, предпросмотр, отмена, один черновик без "
              "получателя, ошибка, медленный запуск и отсутствие клиента. Вызовов connect к IP — 0.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.workspace:
        test(args.workspace, binary)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-share-") as tmp:
            desk["isolated"](Path(tmp), binary, False, script=__file__)
