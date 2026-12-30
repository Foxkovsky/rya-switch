"""E01–E02. Invoked by check-search.py --all on its private X11 desktop."""
import os
from pathlib import Path
import runpy
import select
import subprocess as sp
import time
from urllib.parse import quote

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need, wait = desk["require"], desk["wait_until"]
QUERY = "тест & 1"
URLS = {
    "yandex": "https://yandex.ru/search/?text=",
    "translate": "https://translate.yandex.ru/?text=",
    "market": "https://market.yandex.ru/search?text=",
    "maps": "https://yandex.ru/maps/?text=",
    "images": "https://yandex.ru/images/search?text=",
    "wikipedia-ru": "https://ru.wikipedia.org/w/index.php?search=",
    "wikipedia-en": "https://en.wikipedia.org/w/index.php?search=",
    "duckduckgo": "https://duckduckgo.com/?q=",
}

# Loaded only into the resident test process. Read visible labels and move
# keyboard focus to a named control. Only XTest presses buttons or enters text.
OBSERVER = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <poll.h>
#include <string.h>
#include <sys/stat.h>
typedef void *P;
typedef const char *S;
typedef struct L { P data; struct L *next, *prev; } L;
extern unsigned long g_signal_connect_data(P,S,void (*)(P,P),P,P,int);
extern L *gtk_window_list_toplevels(void), *gtk_container_get_children(P);
extern void g_list_free(L*), gtk_widget_grab_focus(P);
extern int gtk_window_is_active(P), gtk_widget_get_mapped(P), gtk_style_context_has_class(P,S);
extern int g_type_check_instance_is_a(P,unsigned long), gtk_widget_has_focus(P);
extern unsigned long gtk_container_get_type(void);
extern P gtk_widget_get_style_context(P);
extern S gtk_window_get_title(P), g_type_name_from_instance(P), gtk_entry_get_text(P);
extern S gtk_button_get_label(P), gtk_entry_get_placeholder_text(P), gtk_label_get_text(P);
typedef struct { P query, site, submit, clear, hint, reset; S preview, notice; } Form;
static int eq(S a,S b) { return a && !strcmp(a,b); }
// Pause only the resident executable's 20 ms command timer. GTK focus
// events and the service socket must still run between click and dispatch.
typedef int (*Callback)(P);
static Callback dispatch;
static int armed, held;
static P releasing;
static int gate(P data) {
    if(held) return 1;
    int focused=releasing && gtk_window_is_active(releasing);
    int keep=dispatch(data);
    if(releasing) {
        printf("dispatched %d\n",focused);
        fflush(stdout);
        releasing=NULL;
    }
    return keep;
}
unsigned g_timeout_add(unsigned ms,Callback fn,P data) {
    unsigned (*real_add)(unsigned,Callback,P)=dlsym(RTLD_NEXT,"g_timeout_add");
    Dl_info info;
    struct stat file,exe;
    if(ms==20 && data && dladdr(fn,&info) && !stat(info.dli_fname,&file) &&
       !stat("/proc/self/exe",&exe) && file.st_dev==exe.st_dev && file.st_ino==exe.st_ino) {
        dispatch=fn;
        return real_add(ms,gate,data);
    }
    return real_add(ms,fn,data);
}
static void after_click(P button,P unused) {
    if(!armed) return;
    armed=0;
    held=1;
    puts("queued");
    fflush(stdout);
}
static void visit(P w,Form *f) {
    if(!gtk_widget_get_mapped(w)) return;
    S kind=g_type_name_from_instance(w);
    if(eq(kind,"GtkLabel")) {
        S text=gtk_label_get_text(w);
        if(gtk_style_context_has_class(gtk_widget_get_style_context(w),"notice")) f->notice=text;
        else if(strstr(text,"  ·  ")) f->preview=text;
    } else if(eq(kind,"GtkButton")) {
        S label=gtk_button_get_label(w);
        if(eq(label,"Искать в браузере")) f->submit=w;
        if(eq(label,"Очистить")) f->clear=w;
        if(eq(label,"Сбросить настройки поиска")) f->reset=w;
        if(label && strstr(label,"＋ ")==label) f->hint=w;
    } else if(eq(kind,"GtkEntry")) {
        S title=gtk_entry_get_placeholder_text(w);
        if(eq(title,"Введите запрос")) f->query=w;
        if(eq(title,"example.org")) f->site=w;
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
    P main=NULL;
    for(L *i=windows; i; i=i->next) {
        P w=i->data;
        if(eq(gtk_window_get_title(w),"Layout Switcher")) {
            main=w;
            if(held || gtk_window_is_active(w)) visit(w,&f);
        }
    }
    g_list_free(windows);
    char cmd[32];
    if(!f.query || !f.site || !f.preview || !f.hint || !f.notice || !fgets(cmd,sizeof(cmd),stdin)) return 1;
    if(held && eq(cmd,"release\n")) {
        held=0;
        releasing=main;
        return 1;
    }
    if(eq(cmd,"suspend\n")) {
        static int connected;
        if(!connected && f.submit && dispatch) {
            g_signal_connect_data(f.submit,"clicked",after_click,NULL,NULL,1); // G_CONNECT_AFTER
            connected=1;
        }
        armed=connected;
    }
    P target=cmd[0]=='s'?f.submit:cmd[0]=='c'?f.clear:cmd[0]=='h'?f.hint:
             cmd[0]=='r'?f.reset:cmd[0]=='d'?f.site:NULL;
    if(target) gtk_widget_grab_focus(target);
    printf("%d\t%s\t%s\t%s\t%s\t%s\n", cmd[0]=='?' || (target && gtk_widget_has_focus(target)),
           gtk_entry_get_text(f.query),gtk_entry_get_text(f.site),f.preview,gtk_button_get_label(f.hint),f.notice);
    fflush(stdout);
    return 1;
}
void gtk_module_init(int *argc, char ***argv) {
    unsetenv("LD_PRELOAD");
    g_timeout_add(20,tick,NULL);
}
"""


def primary():
    return sp.run(["xclip", "-selection", "primary", "-o"], text=True, capture_output=True,
                  timeout=3).stdout


def exercise(service, editor, binding, cli, active, press, tracer,
             doc, original, receiver, stub):
    expected = []
    editor_window = sp.check_output(["xdotool", "getactivewindow"], text=True).strip()
    need(active(editor), "Нет фокуса Xed")

    def untouched():
        actual = receiver.read_text().splitlines() if receiver.exists() else []
        need(actual == expected, f"Неверная передача — {actual!r}, ожидалось {expected!r}")

    def ui(control="?"):
        need(active(service), "Поиск потерял фокус")
        tracer.stdin.write((control + "\n").encode())
        tracer.stdin.flush()
        need(select.select([tracer.stdout], [], [], 3)[0], "Нет окна поиска или сведений об адресате")
        fields = tracer.stdout.readline().decode().rstrip("\n").split("\t")
        need(len(fields) == 6 and fields[0] == "1", f"Нет поля {control} — {fields!r}")
        return fields[1:]  # query, site, visible preview, suggestion, notice

    def button(control):
        ui(control)
        press(service, "space")
        time.sleep(.15)

    def interrupt_submit(action):
        ui("suspend")
        window = sp.check_output(["xdotool", "getactivewindow"], text=True).strip()
        press(service, "space")
        need(select.select([tracer.stdout], [], [], 3)[0] and tracer.stdout.readline() == b"queued\n",
             "Не подтверждена постановка команды в очередь")
        untouched()
        if action == "stop":
            need(cli("stop") == "Остановлен", "Остановка во время подтверждения")
            tracer.wait(timeout=6)
            untouched()
            return
        if action == "pause":
            need("Пауза" in cli("pause"), "Пауза во время подтверждения")
        else:
            sp.run(["xdotool", "windowactivate", "--sync", editor_window], timeout=3, check=True)
            wait(lambda: active(editor), "Потеря фокуса после подтверждения")
        tracer.stdin.write(b"release\n")
        tracer.stdin.flush()
        expected_focus = b"dispatched 1\n" if action == "pause" else b"dispatched 0\n"
        need(select.select([tracer.stdout], [], [], 3)[0] and tracer.stdout.readline() == expected_focus,
             "Фокус GTK перед обработкой подтверждения")
        if action == "pause":
            wait(lambda: "Поиск отключён" in ui()[-1], "Подтверждение на паузе не отклонено")
            need("Работает" in cli("resume"), "Не удалось снять паузу")
        else:
            sp.run(["xdotool", "windowactivate", "--sync", window], timeout=3, check=True)
            wait(lambda: active(service), "Возврат к отклонённому запросу")
            need("Поиск потерял фокус" in ui()[-1], "Потеря фокуса не отклонила запрос")
        untouched()

    def verify_query(engine, query, site=""):
        preview = ("site:" + site + " " if site else "") + query if query else "Введите запрос."
        expected_fields = [query, site, engine + "  ·  " + preview]
        wait(lambda: ui()[:3] == expected_fields, "Просмотр адресата " + repr(expected_fields))
        untouched()

    def close(pid):
        press(service, "alt+F4")
        wait(lambda: active(pid), "Возврат к документу")
        untouched()

    def select_text():
        if primary() != QUERY:
            for key in ["ctrl+Home"] + ["Right"] * 7 + ["Shift+Right"] * len(QUERY):
                need(active(editor), "Нет фокуса Xed")
                sp.run(["xdotool", "key", "--delay", "18", key], timeout=3, check=True)
            wait(lambda: primary() == QUERY, "Выделение в Xed")
        press(editor, binding)
        wait(lambda: active(service), "Открытие поиска из Xed")
        time.sleep(.14)

    def confirm(engine, query, site="", failed=False):
        verify_query(engine, query, site)
        button("submit")
        expected.append(URLS[engine] + quote(("site:" + site + " " if site else "") + query, safe=""))
        wait(lambda: receiver.exists() and len(receiver.read_text().splitlines()) >= len(expected),
             "Подтверждённое обращение к локальному обработчику")
        status = "Не удалось открыть поиск" if failed else "Запрос передан браузеру"
        wait(lambda: status in ui()[-1], status)
        verify_query(engine, query, site)

    def document():
        press(editor, "ctrl+a")
        need(primary().removesuffix("\n") == original, "Изменился текст Xed")
        press(editor, "ctrl+s")
        wait(lambda: doc.read_text().endswith("\n"), "Сохранение в Xed")
        need(doc.read_text().removesuffix("\n") == original, "Испорчен файл Xed")
        untouched()

    press(editor, "ctrl+Home", "End", "x", "BackSpace", "ctrl+Home")
    select_text()
    verify_query("wikipedia-ru", QUERY)
    close(editor)  # cancel the populated field
    select_text()
    verify_query("wikipedia-ru", QUERY)
    interrupt_submit("focus")
    verify_query("wikipedia-ru", QUERY)
    interrupt_submit("pause")
    close(editor)
    select_text()
    button("clear")
    verify_query("wikipedia-ru", "")
    button("submit")
    need("Введите запрос" in ui()[-1], "Пустая строка не отклонена")
    close(editor)
    press(editor, "ctrl+a", binding)
    time.sleep(.3)
    need(active(editor), "Передано многострочное выделение")
    document()
    print("E01 · отмена, потеря фокуса, очистка, пустой запрос, две строки — 0 передач", flush=True)

    for engine in URLS:
        cli("set", "search-engine", engine)
        cli("status")  # reload through the running service
        select_text()
        verify_query(engine, QUERY)
        close(editor)  # cancel an identical request for this specific destination
        select_text()
        confirm(engine, QUERY)
        close(editor)
        print(engine, "отмена — 0, подтверждение — 1", expected[-1], flush=True)

    document()
    select_text()
    ui("domain")
    need(active(service), "Нет фокуса при выборе сайта")
    sp.run(["xdotool", "type", "--delay", "18", "example.org"], timeout=4, check=True)
    button("submit")
    need("Подтвердите сайт" in ui()[-1], "Неподтверждённый домен не отклонён")
    untouched()
    ui("domain")
    press(service, "Return")
    verify_query("duckduckgo", QUERY, "example.org")
    need(ui()[3] == "＋ документация", "Нет локальной подсказки")
    button("hint")
    suggested = QUERY + " документация"
    verify_query("duckduckgo", suggested, "example.org")
    close(editor)
    select_text()
    button("hint")
    confirm("duckduckgo", suggested, "example.org")
    Path(str(receiver) + ".fail").touch()
    confirm("duckduckgo", suggested, "example.org", failed=True)
    need(os.access(stub, os.X_OK), "Нет тестового обработчика")
    disabled = stub.rename(stub.with_suffix(".disabled"))  # The PATH contains only this directory.
    button("submit")
    wait(lambda: "Не удалось запустить xdg-open" in ui()[-1], "Ошибка отсутствующего обработчика")
    verify_query("duckduckgo", suggested, "example.org")
    close(editor)
    document()
    disabled.rename(stub)
    select_text()
    interrupt_submit("stop")
    print("E01 · потеря фокуса, пауза и остановка после нажатия кнопки — 0 передач", flush=True)
    print("E02 · сайт, подсказка, отмена, повтор, ошибка и отсутствие xdg-open. Запрос сохранён.", flush=True)
