"""Private, dynamically registered IBus frontend. No system files or key grabs."""
import gi
import json
import os
import re
import select
import signal
import sys
import time

gi.require_version("IBus", "1.0")
from gi.repository import Gio, GLib, IBus as I

I.init()
BUS = I.Bus.new()
LOOP = GLib.MainLoop()
NAME = "layout-switcher-ru-en"
PRIVATE = I.InputHints.PRIVATE | I.InputHints.HIDDEN_TEXT | I.InputHints.NO_SPELLCHECK
WORD = re.compile(r"(?:^|\s)([A-Za-zА-Яа-яЁё]{1,64})\Z")
CTRL_ALT = I.ModifierType.CONTROL_MASK | I.ModifierType.MOD1_MASK
MODIFIERS = CTRL_ALT | I.ModifierType.SHIFT_MASK | I.ModifierType.MOD5_MASK | I.ModifierType.SUPER_MASK | I.ModifierType.MOD4_MASK
EXCLUDED = {"layout-switcher", "gnome-terminal-server", "x-terminal-emulator", "tilix",
            "konsole", "xterm", "kitty", "alacritty", "velocitty", "xfce4-terminal",
            "keepassxc", "bitwarden", "gcr-prompter", "pinentry", "sudo", "fake"}


def current():
    desc = BUS.get_global_engine()
    return desc.get_name() if desc else ""


def request(app, op, word, session):
    # stdin/stdout are ends of a private socketpair, not a terminal or a log.
    packet = dict(app=app, op=op, word=word, session=session)
    print(json.dumps(packet), flush=True)
    if not select.select([sys.stdin], [], [], 0.35)[0]:
        LOOP.quit()  # a late response must never be applied to a later word
        return None
    return json.loads(sys.stdin.readline(2048))


class Engine(I.Engine):
    __gtype_name__ = "LayoutSwitcherIBusEngine"
    path = ""
    app = ""
    caps = 0
    safe = True
    typed = 0
    protected = False
    undo = None
    # Cinnamon replaces the whole engine on a layout change. Keep no input
    # string, only a one-use match for the same client, context and position.
    last_edit = None
    reconnected = None
    pending = ""
    session = ""
    timer = 0

    def forget(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.pending = self.session = ""

    def finish_word(self, word):
        self.forget()
        self.update_preedit_text(I.Text.new_from_string(""), 0, False)
        if word:
            self.commit_text(I.Text.new_from_string(word))

    def applied(self):
        # Let the current ProcessKeyEvent reply reach the bus before the
        # compositor can replace our engine while handling a layout change.
        path = self.path

        def notify():
            if path and self.path == path and BUS.current_input_context() == path:
                BUS.get_connection().flush_sync(None)
                print("applied", flush=True)
            return False

        GLib.idle_add(notify)

    def expire(self):
        self.timer = 0
        if self.pending and self.path and BUS.current_input_context() == self.path:
            self.finish_word(self.pending)
        else:
            self.forget()
        return False

    def compose(self, key, mods):
        # Chromium exposes preedit but no text replacement. Use the standard
        # input-method composition, with focus-out commit handled by IBus.
        # The client sees the pending word, and owns selection replacement.
        char = I.keyval_to_unicode(key)
        letter = not mods & ~I.ModifierType.SHIFT_MASK and re.fullmatch("[a-zA-Zа-яА-ЯёЁ]", char)
        if letter and len(self.pending) < 64:
            if not self.pending:
                start = request(self.app, "begin", "", "")
                if not start:
                    return False
                self.session = start[1]
            self.pending += char
        elif not self.pending:
            return False
        elif not mods and key == I.KEY_BackSpace:
            self.pending = self.pending[:-1]
            if not self.pending:
                self.finish_word("")
                return True
        elif key == I.KEY_space and not mods:
            word = self.pending
            if BUS.current_input_context() == self.path:
                result = request(self.app, "space", word, self.session)
                if BUS.current_input_context() == self.path:
                    self.finish_word((result[0] if result else word) + " ")
                    if result:
                        self.applied()
                    return True
            self.forget()
            return False
        else:
            self.finish_word(self.pending)
            return False
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(900, self.expire)
        self.update_preedit_text_with_mode(I.Text.new_from_string(self.pending), len(self.pending),
                                           True, I.PreeditFocusMode.COMMIT)
        return True


    def clear(self):
        self.forget()
        self.undo = None
        self.typed = 0

    def do_reset(self):
        # Firefox resets the IM context after every character in a textarea.
        # Keep only the length until the next boundary in that same context.
        if self.app not in ("firefox", "firefox-bin"):
            self.clear()
        self.get_surrounding_text()

    def do_enable(self):
        self.clear()
        self.do_reset()

    def do_disable(self):
        self.path = self.app = ""
        self.clear()

    def do_focus_in_id(self, path, client):
        self.clear()
        self.path = path
        self.app = client.split(":", 1)[-1] if ":" in client else "unknown"
        if client == "fake" or self.app.lower() in EXCLUDED:
            self.app = ""
        self.do_reset()

    def do_focus_out_id(self, path):
        if path == self.path:
            self.do_disable()

    def do_set_capabilities(self, caps):
        self.caps = caps
        self.clear()

    def do_set_content_type(self, purpose, hints):
        self.protected = purpose in (I.InputPurpose.PASSWORD, I.InputPurpose.PIN)
        self.safe = purpose == I.InputPurpose.FREE_FORM and not hints & PRIVATE
        if not self.safe:
            Engine.last_edit = Engine.reconnected = None
        self.clear()

    def do_process_key_event(self, key, code, state):
        if state & I.ModifierType.RELEASE_MASK:
            return False
        if not (self.path and self.app and self.safe):
            self.clear()
            return False
        mods = state & MODIFIERS
        if key in (I.KEY_Control_L, I.KEY_Control_R, I.KEY_Alt_L, I.KEY_Alt_R,
                   I.KEY_Shift_L, I.KEY_Shift_R):
            return False
        saved = Engine.reconnected
        Engine.last_edit = Engine.reconnected = None
        if not self.caps & I.Capabilite.SURROUNDING_TEXT:
            if self.caps & I.Capabilite.PREEDIT_TEXT and self.app.lower() in (
                    "chromium", "chrome", "google-chrome", "codex", "electron", "brave-browser"):
                try:
                    return self.compose(key, mods)
                except Exception:
                    if self.pending:
                        self.finish_word(self.pending)
                    LOOP.quit()
            return False
        if key == I.KEY_space and not mods and self.typed:
            op = "space"
        elif mods == CTRL_ALT and key in (I.KEY_j, I.KEY_Cyrillic_o):
            op = "manual"
        elif mods == CTRL_ALT and key in (I.KEY_u, I.KEY_Cyrillic_ghe):
            op = "undo"
        else:
            # Only a count, never a stream of typed characters. Editing,
            # paste, shortcuts and navigation break the run.
            self.undo = None
            self.typed = min(65, self.typed + 1) if (
                not mods & ~I.ModifierType.SHIFT_MASK and
                I.keyval_to_unicode(key).isalpha()) else 0
            return False
        typed, previous = self.typed, self.undo
        if op == "undo" and not previous and saved and saved[:2] == (self.path, self.app):
            previous = saved[2]
        self.clear()
        try:
            return self.replace(op, typed, previous)
        except Exception:
            # Don't write exception details containing client data to stderr.
            self.clear()
            return False

    def replace(self, op, typed, previous):
        text, pos, anchor = self.get_surrounding_text()
        if pos != anchor or pos <= 0 or not text:
            return False
        value = text.get_text()
        if pos > len(value) or (pos < len(value) and not value[pos].isspace()):
            return False
        prefix = value[max(0, pos - 66):pos]
        tail = " " if op == "undo" and prefix.endswith(" ") else ""
        match = WORD.search(prefix.removesuffix(tail))
        if not match:
            return False
        word = match[1]
        if op == "space" and typed != len(word):
            return False
        session = ""
        if op == "undo":
            if not previous or previous[:2] != (pos, hash(prefix)) or time.monotonic() > previous[2]:
                return False
            session = previous[3]
        if BUS.current_input_context() != self.path:
            return False
        result = request(self.app, op, word, session)
        if not result:
            return False
        replacement, epoch = result
        # IBus routes these operations to the active input context. Never use
        # global BackSpace, fake keystrokes or a clipboard fallback here.
        if BUS.current_input_context() != self.path:
            return False
        new = replacement + (" " if op == "space" else tail)
        count = len(word) + len(tail)
        self.delete_surrounding_text(-count, count)
        self.commit_text(I.Text.new_from_string(new))
        self.applied()
        if op != "undo":
            end = pos - count + len(new)
            sent = (value[max(0, end - 66):pos-count] + new)[-66:]
            self.undo = (end, hash(sent), time.monotonic() + 8, epoch)
            Engine.last_edit = (self.path, self.app, self.undo)
        return True


class Factory(I.Factory):
    serial = 0

    def do_create_engine(self, name):
        if name != NAME:
            return None
        self.serial += 1
        self.engine = Engine(connection=BUS.get_connection(), engine_name=name,
                             object_path=f"/org/freedesktop/IBus/Engine/LayoutSwitcher{self.serial}",
                             has_focus_id=True)
        return self.engine


def release(*_):
    LOOP.quit()
    return False


def selected(bus, result, *_):
    try:
        if bus.set_global_engine_async_finish(result) and current() == NAME:
            print("ready", flush=True)
            return
    except Exception:
        pass
    release()


def cinnamon_layout():
    if "cinnamon" not in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
        return None
    try:
        dbus = Gio.bus_get_sync(Gio.BusType.SESSION)
        rows, = dbus.call_sync(
            "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "GetInputSources",
            None, None, Gio.DBusCallFlags.NO_AUTO_START, 180, None).unpack()
        active = [r[1] for r in rows if r[0] == "xkb" and r[-1]]
        if len(active) == 1 and active[0].split("+")[0] in ("us", "gb", "ru"):
            return active[0]
    except GLib.Error:
        pass
    return None


def main():
    if not BUS.is_connected():
        return 3
    previous = current()
    if not previous.startswith(("xkb:us:", "xkb:gb:", "xkb:ru:")):
        return 4
    factory = Factory(connection=BUS.get_connection(), object_path=I.PATH_FACTORY)
    component = I.Component.new("org.freedesktop.IBus.LayoutSwitcher", "Layout Switcher",
                                "1.0", "", "Layout Switcher", "", "", "")
    component.add_engine(I.EngineDesc.new(NAME, "Layout Switcher", "RU ↔ EN", "en", "",
                                          "Layout Switcher", "layout-switcher", "default"))
    if not BUS.register_component(component):
        return 3
    BUS.connect("disconnected", release)
    BUS.set_watch_ibus_signal(True)
    layout = cinnamon_layout()

    suspended = False
    pending = 0

    def resume():
        nonlocal suspended, pending, layout
        pending = 0
        if suspended and current() == "xkb:us::eng" and cinnamon_layout():
            suspended = False
            layout = cinnamon_layout()
            BUS.set_global_engine_async(NAME, 1800, None, selected, None)
        return False

    def reloaded(*_):
        # Cinnamon drops IM sources on entering a password field, then
        # reloads them on leaving it. A browser can emit several paired
        # transitions during one focus change. The engine independently
        # checks purpose/flags again for every new input context.
        nonlocal pending
        if not suspended:
            return
        if pending:
            GLib.source_remove(pending)
            pending = 0
        else:
            pending = GLib.timeout_add(60, resume)

    if layout:
        session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        session_bus.signal_subscribe("org.Cinnamon", "org.Cinnamon", "InputSourcesChanged",
                                     "/org/Cinnamon", None, Gio.DBusSignalFlags.NONE, reloaded)

    def changed(bus, name):
        nonlocal layout, suspended
        if name == NAME:
            return
        # Cinnamon's keyboardManager resets the echo engine to xkb:us::eng
        # for BOTH XKB layouts. Only reconnect on a confirmed XKB transition.
        # An explicit switch to another IM always takes precedence.
        active = cinnamon_layout()
        engine = getattr(factory, "engine", None)
        if name == "xkb:us::eng" and layout and active and engine and engine.protected:
            suspended = True
            print("suspended", flush=True)
            return
        if (name == "xkb:us::eng" and layout and active and active != layout
                and current() == name):
            layout = active
            edit = Engine.last_edit
            if edit and time.monotonic() <= edit[2][2] - 7 and edit[0] == bus.current_input_context():
                Engine.reconnected = edit
            Engine.last_edit = None
            bus.set_global_engine_async(NAME, 1800, None, selected, None)
        else:
            release()

    BUS.connect("global-engine-changed", changed)
    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_ERR, release)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, release)
    try:
        BUS.set_global_engine_async(NAME, 1800, None, selected, None)
        LOOP.run()
    finally:
        if BUS.is_connected():
            restore = current()
            if restore == NAME:
                engine = getattr(factory, "engine", None)
                if engine and engine.pending and BUS.current_input_context() == engine.path:
                    engine.finish_word(engine.pending)
                restore = previous
                BUS.set_global_engine(previous)
            # Some daemons clear GlobalEngine when the dynamic factory
            # disconnects, even AFTER the switch above succeeded. Check
            # from a fresh connection, leaving any user choice alone.
            BUS.get_connection().close_sync(None)
            if restore and restore != NAME:
                os.execl(sys.executable, sys.executable, "-I", "-B", "-c", RESTORE, restore)
    return 5


RESTORE = """
import gi, sys, time
gi.require_version("IBus", "1.0")
from gi.repository import IBus
time.sleep(0.10)
IBus.init()
bus = IBus.Bus.new()
if bus.is_connected() and not bus.get_global_engine():
    bus.set_global_engine(sys.argv[1])
sys.exit(5)
"""

sys.exit(main())
