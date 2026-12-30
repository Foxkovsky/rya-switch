"""Client opened before IBus activation inside the disposable Wayland guest."""

import os
from pathlib import Path
import re
import runpy
import time
from urllib.parse import unquote


def exercise(name, seat, cli):
    import gi
    gi.require_version("IBus", "1.0")
    from gi.repository import IBus

    test = runpy.run_path("/test/check-system-input.py")
    apps, need = test["apps"], test["need"]
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    address_file = runtime / "ibus-address"
    need(os.environ.get("IBUS_ADDRESS_FILE") == str(address_file), "Unexpected guest IBus address")
    test["wait"](address_file.is_file, "Cinnamon IBus address")
    IBus.init()
    bus = IBus.Bus.new()
    need(bus.is_connected(), "Could not connect to guest IBus")

    def current():
        desc = bus.get_global_engine()
        return desc.get_name() if desc else ""

    need(bus.set_global_engine(test["DEFAULT"]), "Missing default XKB engine")
    test["wait"](lambda: current() == test["DEFAULT"], "initial engine")
    need(cli("status") == "Остановлен" and cli("get", "system-input") == "false", "Stale profile")
    env = dict(os.environ, WAYLAND_DEBUG="client", MOZ_ENABLE_WAYLAND="1", MOZ_CRASHREPORTER_DISABLE="1")
    if name.startswith("qt"):
        qt = runpy.run_path("/test/check-ibus-qt.py")
        cmd, target = qt["qt_client"](name[-1]), None
        env.update(QT_QPA_PLATFORM="wayland", QT_IM_MODULE="ibus")
    elif name == "chatgpt":
        search = runpy.run_path("/test/check-ibus-codex.py")
        cmd, target = search["command"](runtime / "profile"), None
        env["CODEX_HOME"] = str(runtime / "codex")

        class SearchSeat(seat):
            in_field = False

            def focused(self):
                return (self.process.poll() is None and
                        search["search_focus"](self.path.read_text(errors="replace"), self.in_field))

        seat = SearchSeat
    elif name == "code":
        cmd, target = apps["command"]("code", "wayland")
        cmd[1:1] = ["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
    else:
        cmd, target = test["client"](name, "wayland")
    if name in ("firefox", "chromium"):
        page = Path("local.html")
        # Never put password-field contents in the window title or QA output.
        page.write_text(page.read_text() + """
<input type="password" autocomplete="off" onfocus="document.title='layout-test:password'"
       oninput="document.title='layout-test:'+(this.value==='ghbdtn '?'untouched':'other')">
<textarea onfocus="document.title='layout-test:plain'"
          oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
    trace = runtime / "client.log"
    print("QA IBus", name, cli("--version"), "Cinnamon Wayland", flush=True)
    with apps["launched"](cmd, env, trace) as app:
        k = seat(app, None, trace)
        deadline = time.monotonic() + 22
        while not k.focused():
            if app.poll() is not None or time.monotonic() >= deadline:
                logs = [row for row in trace.read_text(errors="replace").splitlines()
                        if not re.match(r"^\[ *[0-9.]+\]", row)]
                raise RuntimeError(f"No {name} focus, {k.title!r}, {logs[-6:]!r}")
            time.sleep(.1)
        time.sleep(1)
        need(k.focused() and k.source() == "us", "Missing initial focus or US layout")
        if name == "chatgpt":
            time.sleep(6)
            k.type([45], [37])
            k.in_field = True
            time.sleep(1)
            test["wait"](k.focused, "Ctrl+K search")
        libraries = Path(f"/proc/{app.pid}/maps").read_text()
        need("liblayout_switcher.so" not in libraries, "Unexpected editor module")
        if name.startswith("qt"):
            need("libibusplatforminputcontextplugin.so" in libraries, "Qt IBus plugin not loaded")
        cli("set", "notifications", "false")
        cli("start", "--headless")
        try:
            need(current() == test["DEFAULT"], "Unrequested engine change")
            cli("set", "system-input", "true")
            # Poll the guest bus first. Spawning CLI processes throughout
            # a cold Electron/IBus startup can starve the guest's data pipe.
            test["wait"](lambda: current() == test["ENGINE"] and "IBus подключён" in cli("status"),
                         "active engine")
            time.sleep(.4)
            if name.startswith("qt"):
                qt["exercise"](k, cli)
            elif name == "chatgpt":
                search["exercise"](k, cli, env)
            else:
                check(name, k, target, cli, test)
        finally:
            cli("stop")
        # A first transient xkb:us can disappear when the dynamic IBus
        # factory disconnects. Check the settled choice after this teardown.
        time.sleep(1)
        test["wait"](lambda: current() == test["DEFAULT"], "Original IBus engine")
        time.sleep(.5)
        need(current() == test["DEFAULT"], "Original IBus engine not restored")
    print("QA PASS IBus", name, flush=True)


def check(name, k, target, cli, test):
    apps, need = test["apps"], test["need"]

    def verify(expected, lang):
        # Allow a preedit-only client to commit its last single letter.
        time.sleep(1.15)
        need(k.focused(), "Lost focus")
        if name in ("firefox", "chromium"):
            marker = re.search(r"layout-test:([a-zA-Z0-9%]*)", k.title)
            need(marker, "Unknown test page")
            actual = unquote(marker[1])
        else:
            k.type([39], [37])
            time.sleep(.55)
            actual = target.read_text().removesuffix("\n")
        active = k.source()
        print("QA IBus", name, repr(actual), active, flush=True)
        need(k.focused() and (actual, active) == (expected, lang),
             f"{name} expected {(expected, lang)}, got {(actual, active)}")

    def clear():
        k.type([38], [37])
        k.type([22])

    cli("pause")
    k.type(apps["GHBDTN"] + [65])
    verify("ghbdtn ", "us")
    clear()
    cli("resume")
    for keys, expected, lang in [(apps["GHBDTN"], "привет ы", "ru"),
                                  (apps["HELLO"], "hello s", "us")]:
        k.type(keys + [65])
        # Do not set or synchronise the layout between the correction and S.
        time.sleep(.55)
        k.type([39])
        verify(expected, lang)
        clear()
    if name in ("firefox", "chromium"):
        k.type([23])
        test["wait"](lambda: k.focused() and "layout-test:password" in k.title, "password field")
        k.type(test["SAMPLE"])
        verify("untouched", "us")
        k.type([23])
        test["wait"](lambda: k.focused() and "layout-test:plain" in k.title, "ordinary field")
        k.type([38, 56, 54, 22, 53, 10, 65])
        verify("abx1 ", "us")
        k.type(test["SAMPLE"])
        verify("abx1 привет ", "ru")
