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

BUS = LOOP = None
NAME = "layout-switcher-ru-en"
PRIVATE = I.InputHints.PRIVATE | I.InputHints.HIDDEN_TEXT | I.InputHints.NO_SPELLCHECK
# QWERTY punctuation can spell Russian letters, e.g. [kt, = хлеб.
# Keep both IBus paths in sync. Rust checks the actual layout and word.
LETTER_KEYS = "`~[]{};:'\",.<>"
KEY_CLASS = "[A-Za-zА-Яа-яЁё" + re.escape(LETTER_KEYS) + "]"
WORD_KEY = re.compile(KEY_CLASS)
WORD = re.compile(r"(?:^|\s)(" + KEY_CLASS + r"{1,64}[!?]*)\Z")
# Guillemets can only be the result of our previous edit, never a trigger.
QUOTED = re.compile(r"(?:^|\s)(«[А-Яа-яЁё]+»[.,:;!?]*)\Z")
CTRL_ALT = I.ModifierType.CONTROL_MASK | I.ModifierType.MOD1_MASK
MODIFIERS = CTRL_ALT | I.ModifierType.SHIFT_MASK | I.ModifierType.MOD5_MASK | I.ModifierType.SUPER_MASK | I.ModifierType.MOD4_MASK
EXCLUDED = {"layout-switcher", "gnome-terminal-server", "x-terminal-emulator", "tilix",
            "konsole", "xterm", "kitty", "alacritty", "velocitty", "xfce4-terminal",
            "keepassxc", "bitwarden", "gcr-prompter", "pinentry", "sudo", "fake",
            "gnome-terminal", "org.gnome.terminal", "org.gnome.console", "kgx",
            "guake", "terminator", "wezterm", "foot", "org.kde.konsole", "x-terminal",
            "org.keepassxc.keepassxc", "1password", "seahorse"}


def cinnamon_metadata(query):
    # Only fixed queries below, never user input or window contents.
    try:
        dbus = Gio.bus_get_sync(Gio.BusType.SESSION)
        ok, data = dbus.call_sync(
            "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "Eval",
            GLib.Variant("(s)", (query,)), GLib.VariantType.new("(bs)"),
            Gio.DBusCallFlags.NO_AUTO_START, 100, None).unpack()
        if ok:
            return json.loads(data)
    except (GLib.Error, TypeError, ValueError):
        pass
    return None


def cinnamon_window():
    # Cinnamon multiplexes all text-input-v3 clients on one IBus path.
    # Clutter HIDDEN_TEXT and SENSITIVE_DATA can be lost en route to IBus.
    data = cinnamon_metadata(
        "(() => { const w = global.display.focus_window; "
        "const im = imports.ui.main.inputMethod; "
        "return w && im && [w.get_wm_class(), w.get_stable_sequence(), "
        "im.content_purpose === 0 && Number.isInteger(im.content_hints) "
        "&& !(im.content_hints & (64 | 128))]; })()")
    if isinstance(data, list) and len(data) == 3:
        app, ident, safe = data
        if isinstance(app, str) and app and isinstance(ident, int):
            return (app.lower(), ident), safe is True
    return None


def cinnamon_suspended():
    return cinnamon_metadata("imports.ui.keyboardManager.getInputSourceManager()._disableIBus")


def current():
    desc = BUS.get_global_engine()
    return desc.get_name() if desc else ""


def script(word):
    word = word.rstrip("!?,.:;")
    if word.lower() in {"class", "const", "return", "print", "план", "вариант",
                        "буква", "клавиша", "переменная", "витамин"}:
        return "x"
    if re.fullmatch("[А-Яа-яЁё]+", word):
        return "r"
    return "e" if re.fullmatch("[A-Za-z]{5,}", word) else "x"


def recent_scripts(prefix):
    # Never pass surrounding text to the worker. Only classify the last
    # three tokens locally, with the same markers as actions::recent_scripts.
    return "".join(script(w) for w in prefix.split()[-3:])


def request(app, op, word, session, recent=""):
    # stdin/stdout are ends of a private socketpair, not a terminal or a log.
    packet = dict(app=app, op=op, word=word, session=session, recent=recent)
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
    proxy = False
    window = None
    boundary = True
    selected_all = False
    safe = True
    typed = 0
    protected = False
    undo = None
    # Cinnamon replaces the whole engine on a layout change. Keep no input
    # string, only a one-use match for the same client, context and position.
    last_edit = None
    reconnected = None
    # Preedit clients have no reliable surrounding text. Retain at most
    # three script markers, scoped to this focus, epoch and keyboard switch.
    hint = last_hint = reconnected_hint = None
    fresh = True
    pending = ""
    session = ""
    timer = 0

    def composing(self):
        return self.proxy or not self.caps & I.Capabilite.SURROUNDING_TEXT

    def focused(self):
        if not self.path or BUS.current_input_context() != self.path:
            return False
        if not self.proxy:
            return True
        active = cinnamon_window()
        if active is None:
            # A busy shell can time out. Recheck the same window and input
            # context before making a decision about a pending word.
            active = cinnamon_window()
        if BUS.current_input_context() != self.path:
            return False
        if active is None:
            return None  # timeout is distinct from a confirmed focus change
        return active[1] and active[0] == self.window

    def forget(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.pending = self.session = ""
        self.hint = None
        self.fresh = False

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
            if path and self.path == path and self.focused():
                BUS.get_connection().flush_sync(None)
                print("applied", flush=True)
            return False

        GLib.idle_add(notify, priority=GLib.PRIORITY_HIGH)

    def expire(self, retry=True):
        self.timer = 0
        if not self.pending:
            return False
        self.boundary = False
        active = self.focused()
        if active is None and retry:
            # One bounded retry. Reset/FocusOut cancels this callback.
            self.timer = GLib.timeout_add(80, self.expire, False)
        elif active:
            self.finish_word(self.pending)
        else:
            self.forget()
        return False

    def compose(self, key, mods):
        # Standard IM composition, with focus-out commit handled by IBus.
        # The client sees the pending word, and owns selection replacement.
        char = I.keyval_to_unicode(key)
        letter = not mods & ~I.ModifierType.SHIFT_MASK and WORD_KEY.fullmatch(char)
        if not mods & ~I.ModifierType.SHIFT_MASK and char in ("!", "?") and self.pending.startswith(("Э", "ББ")):
            letter = True
        delimiter = not mods and key in (I.KEY_space, I.KEY_Tab, I.KEY_Return, I.KEY_KP_Enter)
        prior_selection = self.selected_all
        self.selected_all = mods == I.ModifierType.CONTROL_MASK and key in (I.KEY_a, I.KEY_Cyrillic_ef)
        if not self.pending and not (self.boundary and letter):
            # Saving does not move the cursor. An ordinary Backspace can
            # expose a path prefix, whereas clearing a selection made by
            # Ctrl+A starts a fresh document.
            if mods == I.ModifierType.CONTROL_MASK and key in (I.KEY_s, I.KEY_Cyrillic_yeru):
                return False
            if not delimiter or key != I.KEY_space:
                self.hint = None
                self.fresh = prior_selection and not mods and key in (I.KEY_BackSpace, I.KEY_Delete)
            # A timeout, filename, URL or the tail of a long word must not
            # turn the following letters into an independent candidate.
            self.boundary = delimiter or (prior_selection and not mods and
                                           key in (I.KEY_BackSpace, I.KEY_Delete))
            return False
        if not self.focused():
            self.boundary = False
            self.forget()
            return False
        if self.pending and not self.boundary:
            # A new key arrived during the bounded retry after timeout.
            # Do not correct the expired word or reorder the two inputs.
            self.finish_word(self.pending)
            self.boundary = delimiter
            return False
        if letter and len(self.pending) < 64:
            if not self.pending:
                start = request(self.app, "begin", "", "")
                if not start or not self.focused():
                    self.hint = None
                    self.fresh = False
                    self.boundary = False
                    return False
                self.session = start[1]
                if self.hint and (self.hint[0] != self.session or time.monotonic() > self.hint[1]):
                    self.hint = None
            self.pending += char
        elif not mods and key == I.KEY_BackSpace:
            self.pending = self.pending[:-1]
            if not self.pending:
                self.finish_word("")
                return True
        elif (key == I.KEY_space and not mods) or (
                mods == CTRL_ALT and key in (I.KEY_j, I.KEY_Cyrillic_o)):
            word = self.pending
            manual = mods == CTRL_ALT
            recent = self.hint[2] if self.hint else ("" if self.fresh else "x")
            result = request(self.app, "manual" if manual else "space", word, self.session,
                             recent if not manual and word in ("b", "jn") else "")
            if self.focused():
                self.boundary = not manual
                output = result[0] if result else word
                session = self.session
                self.finish_word(output + ("" if manual else " "))
                if not manual:
                    self.hint = (session, time.monotonic() + 15, (recent + script(output))[-3:])
                    if self.proxy:
                        Engine.last_hint = (self.path, self.app, self.window, self.hint, time.monotonic() + 5)
                if result:
                    self.applied()
                return not manual or result is not None
            self.boundary = False
            self.forget()
            return False
        else:
            self.boundary = delimiter
            self.hint = None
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
        keep_length = not self.composing() and self.app in ("firefox", "firefox-bin")
        typed = self.typed
        if self.hint:
            Engine.last_hint = None
        self.clear()
        if keep_length:
            self.typed = typed
        self.request_context()

    def request_context(self):
        if self.path and self.app and self.safe and not self.composing():
            self.get_surrounding_text()

    def do_enable(self):
        self.clear()
        self.do_reset()

    def do_disable(self):
        self.path = self.app = ""
        self.window = None
        self.clear()

    def do_focus_in_id(self, path, client):
        # A normal focus change invalidates any tentative handoff. Only a
        # confirmed XKB transition below can arm it for a new instance.
        Engine.last_hint = None
        self.clear()
        self.boundary = True
        self.selected_all = False
        self.path = path
        # The compositor proxies multiple Wayland clients under a single
        # IBus context. It cannot identify the original program for us.
        self.proxy = client == "cinnamon"
        active = cinnamon_window() if self.proxy else None
        if self.proxy and active is None and BUS.current_input_context() == path:
            active = cinnamon_window()
        self.window = active[0] if active else None
        self.app = client.split(":", 1)[-1] if ":" in client else "unknown"
        if self.proxy:
            self.app = self.window[0] if self.window else ""
        if client == "fake" or self.app.lower() in EXCLUDED or self.app.lower().startswith("pinentry-"):
            self.app = ""
        self.do_reset()
        self.fresh = True

    def do_focus_out_id(self, path):
        if path == self.path:
            # Cinnamon may send FocusOut just before GlobalEngineChanged.
            # Allow that pair briefly, never a later change in another field.
            hint = Engine.last_hint
            if hint and hint[:3] == (path, self.app, self.window):
                Engine.last_hint = (*hint[:4], min(hint[4], time.monotonic() + .5))
            self.do_disable()

    def do_set_capabilities(self, caps):
        if self.caps == caps:
            return
        self.caps = caps
        self.clear()
        self.request_context()

    def do_set_content_type(self, purpose, hints):
        self.protected = purpose in (I.InputPurpose.PASSWORD, I.InputPurpose.PIN)
        safe = purpose == I.InputPurpose.FREE_FORM and not hints & PRIVATE
        if safe == self.safe:
            return
        self.safe = safe
        if not self.safe:
            Engine.last_edit = Engine.reconnected = None
            Engine.last_hint = Engine.reconnected_hint = None
        self.clear()
        self.request_context()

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
        hint = Engine.reconnected_hint
        Engine.last_hint = Engine.reconnected_hint = None
        if self.proxy and not self.pending and hint and hint[:3] == (self.path, self.app, self.window):
            self.hint = hint[3]
        # A Wayland text-input proxy may advertise surrounding text even
        # when the actual editor provides a stale or synthetic document.
        # In that case compose only the current word, never delete text.
        if self.composing():
            if self.caps & I.Capabilite.PREEDIT_TEXT and self.caps & I.Capabilite.FOCUS:
                try:
                    return self.compose(key, mods)
                except Exception:
                    if self.pending and self.focused():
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
            char = I.keyval_to_unicode(key)
            self.typed = min(65, self.typed + 1) if (
                not mods & ~I.ModifierType.SHIFT_MASK and
                (WORD_KEY.fullmatch(char) or (self.typed and char in ("!", "?")))) else 0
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
        if op == "undo" and not match:
            match = QUOTED.search(prefix.removesuffix(tail))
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
        recent = recent_scripts(prefix[:match.start(1)]) if op == "space" and word in ("b", "jn") else ""
        result = request(self.app, op, word, session, recent)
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
    global BUS, LOOP
    I.init()
    BUS = I.Bus.new()
    LOOP = GLib.MainLoop()
    if not BUS.is_connected():
        return 3
    previous = current()
    if not previous.startswith(("xkb:us:", "xkb:gb:", "xkb:ru:")):
        return 4
    factory = Factory(connection=BUS.get_connection(), object_path=I.PATH_FACTORY)
    component = I.Component.new("org.freedesktop.IBus.LayoutSwitcher", "RЯ Switch",
                                "1.0", "", "RЯ Switch", "", "", "")
    component.add_engine(I.EngineDesc.new(NAME, "RЯ Switch", "RU ↔ EN", "en", "",
                                          "RЯ Switch", "layout-switcher", "default"))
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
        if (suspended and current() == "xkb:us::eng" and cinnamon_layout()
                and cinnamon_suspended() is False):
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
        if (name == "xkb:us::eng" and layout and active
                and (cinnamon_suspended() is True or (engine and engine.protected))):
            suspended = True
            print("suspended", flush=True)
            # The shell's reload and the IBus notification travel on
            # different buses. Either can reach this process first.
            reloaded()
            return
        if (name == "xkb:us::eng" and layout and active and active != layout
                and current() == name):
            layout = active
            edit = Engine.last_edit
            if edit and time.monotonic() <= edit[2][2] - 7 and edit[0] == bus.current_input_context():
                Engine.reconnected = edit
            Engine.last_edit = None
            hint = Engine.last_hint
            if hint and hint[0] == bus.current_input_context() and time.monotonic() <= hint[4]:
                Engine.reconnected_hint = hint
            Engine.last_hint = None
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
                if engine and engine.pending and engine.focused():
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
IBus.init()
bus = IBus.Bus.new()
for delay in (0.06, 0.12, 0.20):
    time.sleep(delay)
    if not bus.is_connected():
        break
    current = bus.get_global_engine()
    if not current:
        bus.set_global_engine(sys.argv[1])
    elif current.get_name() != sys.argv[1]:
        break
sys.exit(5)
"""

if __name__ == "__main__":
    sys.exit(main())
