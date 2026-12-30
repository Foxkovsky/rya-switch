"""Проверить назначение и конфликты сочетаний в CLI и окне настроек GTK.

python3 -B tools/check-shortcuts.py /путь/к/layout-switcher [--cinnamon]
X11 использует схемы Cinnamon в изолированном профиле. Флаг --cinnamon
дополнительно запускает настоящий вложенный Cinnamon Wayland.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import select
import signal
import subprocess as sp
import tempfile
import time

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need, wait = desk["require"], desk["wait_until"]

# Loaded only into the test server. Invoke GTK buttons within its own active
# window. There is no global keyboard grab or keyboard event injection.
PROBE = r"""
#include <stdio.h>
#include <stdlib.h>
#include <poll.h>
#include <string.h>
typedef void *P;
typedef const char *S;
typedef struct L { P data; struct L *next, *prev; } L;
extern unsigned g_timeout_add(unsigned, int (*)(P), P);
extern L *gtk_window_list_toplevels(void), *gtk_container_get_children(P);
extern void g_list_free(L*), gtk_button_clicked(P), gtk_entry_set_text(P,S);
extern int gtk_window_is_active(P), gtk_widget_get_mapped(P), gtk_style_context_has_class(P,S);
extern int gtk_combo_box_set_active_id(P,S), g_type_check_instance_is_a(P,unsigned long);
extern unsigned long gtk_container_get_type(void);
extern P gtk_widget_get_parent(P), gtk_widget_get_style_context(P);
extern S gtk_window_get_title(P), g_type_name_from_instance(P), gtk_entry_get_text(P);
extern S gtk_combo_box_get_active_id(P), gtk_entry_get_placeholder_text(P), gtk_label_get_text(P);
typedef struct { P page, list, key, value, save, remove, notice, preset, xed; } Form;
static int eq(S a, S b) { return a && !strcmp(a,b); }
static void visit(P w, Form *f) {
    if(!gtk_widget_get_mapped(w)) return;
    S kind=g_type_name_from_instance(w);
    if(eq(kind,"GtkLabel")) {
        S text=gtk_label_get_text(w);
        if(gtk_style_context_has_class(gtk_widget_get_style_context(w),"notice")) f->notice=w;
        P p=gtk_widget_get_parent(w);
        while(p && !eq(g_type_name_from_instance(p),"GtkButton")) p=gtk_widget_get_parent(p);
        if(p && eq(text,"Правила и клавиши")) f->page=p;
        if(p && eq(text,"Добавить сочетания")) f->preset=p;
        if(p && eq(text,"Открыть Xed")) f->xed=p;
        if(eq(text,"Сохранить")) f->save=p;
        if(eq(text,"Удалить")) f->remove=p;
    } else if(eq(kind,"GtkComboBoxText") && eq(gtk_combo_box_get_active_id(w),"exceptions")) {
        f->list=w;
    } else if(eq(kind,"GtkEntry")) {
        S title=gtk_entry_get_placeholder_text(w);
        if(eq(title,"Имя или сокращение")) f->key=w;
        if(eq(title,"Значение")) f->value=w;
    }
    if(!g_type_check_instance_is_a(w,gtk_container_get_type())) return;
    L *l=gtk_container_get_children(w);
    for(L *i=l; i; i=i->next) visit(i->data,f);
    g_list_free(l);
}
static int tick(P unused) {
    struct pollfd fd={.fd=0,.events=POLLIN};
    if(poll(&fd,1,0)<=0 || !(fd.revents&POLLIN)) return 1;
    L *windows=gtk_window_list_toplevels();
    Form f={0};
    for(L *i=windows; i; i=i->next) {
        P w=i->data;
        if(eq(gtk_window_get_title(w),"Layout Switcher") && gtk_window_is_active(w)) visit(w,&f);
    }
    g_list_free(windows);
    char cmd[128];
    if(!f.page || !fgets(cmd,sizeof(cmd),stdin)) return 1;
    cmd[strcspn(cmd,"\n")]=0;
    if(eq(cmd,"page")) gtk_button_clicked(f.page);
    else if(eq(cmd,"list") && f.list) gtk_combo_box_set_active_id(f.list,"hotkeys");
    else if(eq(cmd,"preset") && f.preset) gtk_button_clicked(f.preset);
    else if(eq(cmd,"xed") && f.xed) gtk_button_clicked(f.xed);
    else if(f.key && f.value && f.save && f.remove && f.notice) {
        if(eq(cmd,"read")) printf("%s\t%s",gtk_entry_get_text(f.value),gtk_label_get_text(f.notice));
        else if(eq(cmd,"remove")) gtk_button_clicked(f.remove);
        else if(cmd[0]=='<') {
            gtk_entry_set_text(f.key,"maximize");
            gtk_entry_set_text(f.value,cmd);
            gtk_button_clicked(f.save);
        } else printf("unknown action");
    } else printf("missing widget");
    puts("");
    fflush(stdout);
    return 1;
}
void gtk_module_init(int *argc, char ***argv) {
    unsetenv("GTK_MODULES");  /* No probe in Xed. */
    g_timeout_add(50,tick,NULL);
}
"""


def check_xed(server, binary):
    child_list = Path(f"/proc/{server.pid}/task/{server.pid}/children")
    module = str(binary.with_name("liblayout_switcher.so").resolve())

    def loaded():
        for pid in child_list.read_text().split():
            path = Path("/proc") / pid
            handle = os.pidfd_open(int(pid))
            try:
                if pid not in child_list.read_text().split() or (path / "exe").resolve() != Path("/usr/bin/xed").resolve():
                    continue
                if module not in (path / "maps").read_text(errors="replace"):
                    continue
                signal.pidfd_send_signal(handle, signal.SIGTERM)
                return True
            finally:
                os.close(handle)
        return False

    wait(loaded, "Запуск Xed с модулем GTK 3 из кнопки")
    wait(lambda: not child_list.read_text().strip(), "Завершение Xed")


def check(binary, env, gui):
    def run(*cmd, reject=False):
        result = sp.run(cmd, env=env, text=True, capture_output=True, timeout=5)
        need(result.returncode == int(reject), f"{cmd} — {result.stderr}")
        if reject:
            need("занято в Cinnamon" in result.stderr, result.stderr)
        return result.stdout.strip()

    def cli(*args, **kw):
        return run(binary, *args, **kw)

    wm = ("org.cinnamon.desktop.keybindings.wm", "toggle-maximized")
    profile = Path(env["XDG_CONFIG_HOME"]) / "layout-switcher/config.json"
    initial = run("gsettings", "get", *wm)
    need("<Alt>F10" in initial, "В тестовой схеме нет Alt+F10 для разворачивания окна")
    need(cli("status") == "Остановлен" and not profile.exists(), "Нужен чистый профиль")

    def scenario(server=None):
        def event(cmd):
            need(server.poll() is None, "Окно уже закрыто")
            server.stdin.write(cmd + "\n")
            server.stdin.flush()
            need(select.select([server.stdout], [], [], 5)[0], "Нет фокуса GTK")
            reply = server.stdout.readline().rstrip("\n")
            time.sleep(.15)
            return reply

        def assign(value, expected, reject=False):
            before = profile.read_bytes() if reject else None
            if server:
                need(event(value) == "", "Недоступны поля настройки сочетания")
                result = event("read").split("\t")
                need(len(result) == 2 and result[0] == expected, f"Поля GTK — {result}")
                if reject:
                    need("занято в Cinnamon" in result[1], f"Нет предупреждения — {result}")
            elif value == "remove":
                cli("remove", "hotkeys", "maximize")
            else:
                cli("put", "hotkeys", "maximize", value, reject=reject)
            need(json.loads(cli("list", "hotkeys")) == ({"maximize": expected} if expected else {}),
                 "Неожиданное назначение")
            if reject:
                need(profile.read_bytes() == before, "Конфликт изменил файл настроек")

        if server:
            cli("show")
            need(event("page") == "" and event("list") == "", "Нет списка сочетаний")
        assign("<Control>b", "<Control>b")
        assign("<Alt>F10", "<Control>b", reject=True)
        assign("<Alt>Tab", "<Control>b", reject=True)
        assign("<Alt><Control>t", "<Control>b", reject=True)  # Cinnamon: <Primary><Alt>t
        try:
            run("gsettings", "set", *wm, "['<Control><Shift>F9']")
            time.sleep(.5)
            assign("<Alt>F10", "<Alt>F10")
            assign("<Shift><Control>F9", "<Alt>F10", reject=True)
            if not server:
                cli("export", "saved.json")
        finally:
            run("gsettings", "reset", *wm)
            need(run("gsettings", "get", *wm) == initial, "Назначение Cinnamon не восстановлено")
        # A newly conflicting saved binding must not prevent removing it.
        assign("remove", "")
        if not server:
            before = profile.read_bytes()
            cli("import", "saved.json", reject=True)
            need(profile.read_bytes() == before, "Конфликт при импорте изменил профиль")
            schema = "org.cinnamon.desktop.keybindings"
            custom = schema + ".custom-keybinding:/org/cinnamon/desktop/keybindings/custom-keybindings/custom0/"
            run("gsettings", "set", custom, "binding", "['<Shift><Control>F7']")
            run("gsettings", "set", schema, "custom-list", "['custom0']")
            assign("<Control><Shift>F7", "", reject=True)

        def preset(reject):
            if server:
                need(event("preset") == "", "Нет кнопки назначения сочетаний")
                notice = event("read")
                need(("занято в Cinnamon" in notice) == reject, notice)
            else:
                cli("shortcuts", reject=reject)

        # A conflict with the third action must prevent all three assignments.
        before = profile.read_bytes()
        try:
            run("gsettings", "set", *wm, "['<Shift><Control><Alt>l']")
            time.sleep(.5)
            preset(True)
            need(profile.read_bytes() == before, "Записана только часть сочетаний")
        finally:
            run("gsettings", "reset", *wm)
        time.sleep(.5)
        preset(False)
        preset(False)
        expected = {key: "<Control><Alt><Shift>" + letter
                    for key, letter in zip(("convert", "undo", "switch"), "jkl")}
        need(json.loads(cli("list", "hotkeys")) == expected, "Ошибка быстрой настройки")
        if server:
            cli("show")
            time.sleep(.2)
            need(event("xed") == "", "Нет кнопки запуска Xed")
            check_xed(server, binary)

    if gui:
        module = Path.cwd() / "form.so"
        sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", module, "-l:libgtk-3.so.0"],
               input=PROBE, check=True, text=True, timeout=10)
        with desk["process"]([binary, "--serve"], env=dict(env, GTK_MODULES=str(module)),
                             text=True, stdin=sp.PIPE, stdout=sp.PIPE) as server:
            wait(lambda: f"PID {server.pid}" in cli("status"), "Запуск Layout Switcher")
            scenario(server)
            cli("stop")
            need(server.wait(timeout=5) == 0, "Ошибка при выходе")
    else:
        scenario()
    print(env["GDK_BACKEND"], "GTK + Xed" if gui else "CLI",
          "— назначение, конфликт, замена, снятие и быстрая настройка OK")


def probe(args):
    runtime = desk["ensure_desktop"](args.workspace)

    def profiles(mode):
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode)
        if mode == "wayland":
            del env["DISPLAY"]
            env.update(WAYLAND_DISPLAY="wayland-0")
        config = Path.cwd() / "cli-profile"
        config.mkdir(mode=0o700)
        check(args.binary, dict(env, XDG_CONFIG_HOME=str(config)), False)
        check(args.binary, env, True)

    if args.cinnamon:
        with desk["cinnamon_desktop"](runtime) as shell:
            profiles("wayland")
            need(shell.poll() is None, "Cinnamon завершил работу")
    else:
        os.environ.update(GSETTINGS_BACKEND="keyfile", XDG_CURRENT_DESKTOP="X-Cinnamon",
                          PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
        with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
            profiles("x11")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        probe(args)
    else:
        for nested in ([False, True] if args.cinnamon else [False]):
            with tempfile.TemporaryDirectory(prefix="layout-shortcuts-") as tmp:
                desk["isolated"](Path(tmp).resolve(), args.binary, nested, script=__file__, timeout=55)
