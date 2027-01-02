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
MARKS = "!?,.:;…"
WORD_TIMEOUT = 900
KEY_CHARS = "A-Za-zА-Яа-яЁё" + re.escape(LETTER_KEYS)
WORD_KEY = re.compile("[" + KEY_CHARS + "]")
WORD = re.compile(r"(?:^|\s)([" + KEY_CHARS + r"!?…]{1,64})\Z")
CTRL_ALT = I.ModifierType.CONTROL_MASK | I.ModifierType.MOD1_MASK
INITIALS = ("b", "d", "f")
CONTEXT_WORDS = (*INITIALS, "jn")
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
    word = word.rstrip(MARKS)
    if word.lower() in {"class", "function", "функция", "кнопка", "const", "return", "print", "план", "диск", "вариант",
                        "буква", "клавиша", "переменная", "витамин"}:
        return "x"
    if re.fullmatch("[А-Яа-яЁё]+", word):
        return "r"
    return "e" if re.fullmatch("[A-Za-z]{5,}", word) else "x"


def recent_scripts(prefix):
    # Never pass surrounding text to the worker. Only classify the last
    # three tokens locally, with the same markers as actions::recent_scripts.
    return "".join(script(w) for w in prefix.split()[-3:])


def wants_context(word):
    return word.partition(" ")[0].rstrip(MARKS) in CONTEXT_WORDS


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
    span = None
    # Cinnamon replaces the whole engine on a layout change. Keep no input
    # string, only a one-use match for the same client, context and position.
    last_edit = None
    reconnected = None
    # One-use handoff across a Cinnamon engine replacement. Preedit clients
    # retain only script markers. Direct clients can recheck a cursor hash.
    hint = last_hint = reconnected_hint = None
    fresh = True
    pending = ""
    session = ""
    timer = 0

    def composing(self):
        return self.proxy or not self.caps & I.Capabilite.SURROUNDING_TEXT

    def remember_context(self):
        Engine.last_hint = (self.path, self.app, self.window,
                            (self.hint, self.span), time.monotonic() + 5)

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

    def finish_sentence(self):
        # Give the recognizer the complete token. In particular a comma
        # may be the last letter of [kt, (хлеб) or an actual separator.
        word = self.pending
        recent = self.hint[2] if self.hint else ("" if self.fresh else "x")
        result = request(self.app, "space", word, self.session, recent if wants_context(word) else "")
        if not self.focused():
            self.forget()
            return
        output = result[0] if result and result[0] else word
        self.finish_word(output)
        self.fresh = output.endswith(("!", "?", "…")) and script(output) == "r"
        if output != word:
            self.applied()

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
            word = self.pending
            if word[-1] in MARKS or (word.startswith(("Э", "ББ")) and word.endswith(("Э", "ЮЮ"))):
                self.finish_sentence()
            else:
                # A pause alone does not complete an unfinished word.
                self.finish_word(word)
        else:
            self.forget()
        return False

    def compose(self, key, mods):
        # Standard IM composition, with focus-out commit handled by IBus.
        # The client sees the pending word, and owns selection replacement.
        char = I.keyval_to_unicode(key)
        letter = not mods & ~I.ModifierType.SHIFT_MASK and WORD_KEY.fullmatch(char)
        if self.pending and not mods & ~I.ModifierType.SHIFT_MASK and char in ("!", "?", "…"):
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
            # Finish a complete multiword quote on its closing delimiter,
            # even if the next key is Return or focus leaves immediately.
            if (" " in self.pending and
                    ((char == "Э" and self.pending.startswith("Э")) or
                     (self.pending.startswith("ББ") and self.pending.endswith("ЮЮ")))):
                result = request(self.app, "space", self.pending, self.session)
                if not self.focused():
                    self.forget()
                    self.boundary = False
                    return False
                if result and result[0].startswith(('"', '«')):
                    self.finish_word(result[0])
                    self.boundary = False
                    return True
        elif not mods and key == I.KEY_BackSpace:
            self.pending = self.pending[:-1]
            if not self.pending:
                self.finish_word("")
                return True
        elif not mods and key in (I.KEY_Return, I.KEY_KP_Enter) and self.pending[-1] in MARKS:
            # Commit only our preedit. The application owns the real Return.
            self.finish_sentence()
            self.boundary = True
            return False
        elif (key == I.KEY_space and not mods) or (
                mods == CTRL_ALT and key in (I.KEY_j, I.KEY_Cyrillic_o)):
            word = self.pending
            manual = mods == CTRL_ALT
            recent = self.hint[2] if self.hint else ("" if self.fresh else "x")
            result = request(self.app, "manual" if manual else "space", word, self.session,
                             recent if not manual and wants_context(word) else "")
            if not self.focused():
                self.boundary = False
                self.forget()
                return False
            if result and not result[0] and not manual:
                # The space is visible as part of the preedit. A reset or
                # focus-out still belongs to the client under COMMIT mode.
                self.pending += " "
            else:
                self.boundary = not manual
                output = result[0] if result and result[0] else word
                session = self.session
                self.finish_word(output + ("" if manual else " "))
                if not manual and output.endswith(("!", "?", "…")) and script(output) == "r":
                    self.fresh = True
                elif not manual:
                    markers = recent + recent_scripts(output)
                    self.hint = (session, time.monotonic() + 15, markers[-3:])
                    if self.proxy:
                        self.remember_context()
                if result:
                    self.applied()
                return not manual or result is not None
        else:
            self.boundary = delimiter
            self.finish_word(self.pending)
            return False
        if self.timer:
            GLib.source_remove(self.timer)
        delay = 2000 if " " in self.pending and self.pending[-1] not in MARKS else WORD_TIMEOUT
        self.timer = GLib.timeout_add(delay, self.expire)
        self.update_preedit_text_with_mode(I.Text.new_from_string(self.pending), len(self.pending),
                                           True, I.PreeditFocusMode.COMMIT)
        return True

    def clear(self):
        self.forget()
        self.undo = None
        self.span = None
        self.typed = 0

    def do_reset(self):
        # Firefox resets the IM context after every character in a textarea.
        # Keep only counters and the checked cursor fingerprint.
        keep_length = not self.composing() and self.app in ("firefox", "firefox-bin")
        typed, span = self.typed, self.span
        if self.hint or self.span:
            Engine.last_hint = None
        self.clear()
        if keep_length:
            self.typed, self.span = typed, span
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
        if self.timer and not self.composing():
            GLib.source_remove(self.timer)
            self.timer = 0
        mods = state & MODIFIERS
        if key in (I.KEY_Control_L, I.KEY_Control_R, I.KEY_Alt_L, I.KEY_Alt_R,
                   I.KEY_Shift_L, I.KEY_Shift_R):
            return False
        if self.span and key in (I.KEY_Super_L, I.KEY_Super_R):
            return False  # Cinnamon consumes Space in Super+Space.
        saved = Engine.reconnected
        Engine.last_edit = Engine.reconnected = None
        hint = Engine.reconnected_hint
        Engine.last_hint = Engine.reconnected_hint = None
        if not self.pending and hint and hint[:3] == (self.path, self.app, self.window):
            markers, span = hint[3]
            if self.proxy:
                self.hint = markers
            elif not self.composing():
                self.span = span
        # A Wayland text-input proxy may advertise surrounding text even
        # when the actual editor provides a stale or synthetic document.
        # In that case compose only the pending input, never delete text.
        if self.composing():
            if self.caps & I.Capabilite.PREEDIT_TEXT and self.caps & I.Capabilite.FOCUS:
                try:
                    return self.compose(key, mods)
                except Exception:
                    if self.pending and self.focused():
                        self.finish_word(self.pending)
                    LOOP.quit()
            return False
        enter = key in (I.KEY_Return, I.KEY_KP_Enter)
        if (key == I.KEY_space or enter) and not mods and self.typed:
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
                (WORD_KEY.fullmatch(char) or (self.typed and char in ("!", "?", "…")))) else 0
            if not self.typed:
                self.span = None
            elif 2 <= self.typed <= 64 and char in MARKS:
                self.watch_end(char)
            return False
        typed, previous, span = self.typed, self.undo, self.span
        if op == "undo" and not previous and saved and saved[:2] == (self.path, self.app):
            previous = saved[2]
        self.clear()
        try:
            return self.replace(op, typed, previous, span, final=enter) and not enter
        except Exception:
            # Don't write exception details containing client data to stderr.
            self.clear()
            return False

    def watch_end(self, mark):
        # The client still owns the keystroke. Arm a single check at the
        # end of its document, keeping no copy of the user's text. Clients
        # with stale surrounding text must wait for an explicit delimiter.
        text, pos, anchor = self.get_surrounding_text()
        if not text or pos != anchor or pos < self.typed - 1:
            return
        value = text.get_text()
        if pos != len(value) or not self.focused():
            return
        prefix = value[-65:] + mark
        match = WORD.search(prefix)
        if not match or len(match[1]) != self.typed:
            return
        start = request(self.app, "begin", "", "")
        if start and self.focused():
            self.timer = GLib.timeout_add(WORD_TIMEOUT, self.expire_end, pos + 1, hash(prefix), start[1])

    def expire_end(self, pos, fingerprint, session):
        self.timer = 0
        if not (self.typed and self.safe and self.app and not self.composing() and self.focused()):
            return False
        if self.replace("space", self.typed, None, self.span, final=True,
                        expected=(pos, fingerprint), session=session):
            self.typed = 0
            self.span = None
        return False

    def replace(self, op, typed, previous, span=None, *, final=False, expected=None, session=""):
        text, pos, anchor = self.get_surrounding_text()
        if pos != anchor or pos <= 0 or not text:
            return False
        value = text.get_text()
        if pos > len(value) or (pos < len(value) and not value[pos].isspace()):
            return False
        prefix = value[max(0, pos - 66):pos]
        if expected and (pos != len(value) or expected != (pos, hash(prefix))):
            return False
        tail = " " if op == "undo" and prefix.endswith(" ") else ""
        body = prefix.removesuffix(tail)
        undo = op == "undo"
        if undo:
            if not previous or previous[:2] != (pos, hash(prefix)) or time.monotonic() > previous[2]:
                return False
            session, length, op = previous[3:]
            word = body[-length:]
        else:
            match = WORD.search(body)
            if not match or (op == "space" and typed != len(match[1])):
                return False
            word = match[1]
            if final and word[-1] not in MARKS:
                return False
            if op == "space" and span and (not session or session == span[4]):
                # Only extend text typed in this context, never a pre-existing
                # phrase next to the cursor. No prior text is kept by GTK.
                start = pos - typed
                if (start == span[0] and time.monotonic() <= span[2]
                        and hash(value[max(0, start - 66):start]) == span[1]
                        and span[3] + typed <= 64):
                    word = body[-(span[3] + typed):]
                    session = span[4]
        if BUS.current_input_context() != self.path:
            return False
        recent = recent_scripts(body[:-len(word)]) if op == "space" and wants_context(word) else ""
        result = request(self.app, op, word, session, recent)
        if not result:
            return False
        replacement, epoch = result
        # IBus routes these operations to the active input context. Never use
        # global BackSpace, fake keystrokes or a clipboard fallback here.
        if BUS.current_input_context() != self.path:
            return False
        if not replacement:
            if op == "space" and not final:
                self.span = (pos + 1, hash((prefix + " ")[-66:]), time.monotonic() + 8,
                             len(word) + 1, epoch)
                if word in INITIALS:
                    self.remember_context()
            return False
        if expected:
            # A delayed edit has no key event holding the caret in place.
            # Recheck after the worker round trip, even in the same client.
            latest, caret, anchor = self.get_surrounding_text()
            if not latest or caret != anchor or caret != pos:
                return False
            now = latest.get_text()
            if (caret != len(now) or now[-66:] != prefix or not self.safe
                    or not self.app or self.composing() or not self.focused()):
                return False
        new = replacement + (" " if op == "space" and not final else tail)
        count = len(word) + len(tail)
        self.delete_surrounding_text(-count, count)
        self.commit_text(I.Text.new_from_string(new))
        self.applied()
        if not undo:
            end = pos - count + len(new)
            sent = (value[max(0, end - 66):pos-count] + new)[-66:]
            reverse = "undo-manual" if op == "manual" else "undo"
            if word[:1] in INITIALS and word[1:2] == " ":
                reverse = "undo-prefix" if word[2:] == replacement[2:] else "undo-pair"
            self.undo = (end, hash(sent), time.monotonic() + 8, epoch, len(replacement), reverse)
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


def xwayland_lost_ru():
    """Check for a US map with a missing second group on Xwayland."""
    import ctypes as c
    try:
        x = c.CDLL("libX11.so.6")
        x.XOpenDisplay.argtypes = [c.c_char_p]
        x.XOpenDisplay.restype = c.c_void_p
        x.XCloseDisplay.argtypes = [c.c_void_p]
        x.XQueryExtension.argtypes = [c.c_void_p, c.c_char_p] + [c.POINTER(c.c_int)] * 3
        x.XkbKeycodeToKeysym.argtypes = [c.c_void_p, c.c_ubyte, c.c_int, c.c_int]
        x.XkbKeycodeToKeysym.restype = c.c_ulong
    except (OSError, AttributeError):
        return False
    dpy = x.XOpenDisplay(None)  # separate from the Wayland GDK display
    if not dpy:
        return False
    try:
        op, ev, err = c.c_int(), c.c_int(), c.c_int()
        if not x.XQueryExtension(
                dpy, b"XWAYLAND", c.byref(op),
                c.byref(ev), c.byref(err)):
            return False
        # Confirm several US positions, not just a missing letter or a
        # different Russian variant. Never read or synthesize key events.
        return all(x.XkbKeycodeToKeysym(dpy, code, 0, 0) == ord(key)
                   and x.XkbKeycodeToKeysym(dpy, code, 1, 0) == 0
                   for code, key in ((24, "q"), (38, "a"), (52, "z")))
    finally:
        x.XCloseDisplay(dpy)


# A fixed query, independent of application or user input. Reapply the
# compositor's current map only if its cached pair and selection still match.
REPAIR_EVAL = """(() => {
  const m = imports.ui.keyboardManager.getInputSourceManager();
  const kb = m._keyboardManager;
  const map = kb?._currentKeymap;
  const sources = Object.values(m._inputSources || {});
  if (!imports.gi.Meta.is_wayland_compositor() || sources.length !== 2 ||
      sources.some(s => s.type !== "xkb") || sources[0].id !== "us" || sources[1].id !== "ru" ||
      m._disableIBus !== false || m._currentSource?.type !== "xkb" ||
      m._currentSource.id !== "ru" || kb?._current?.groupIndex !== 1 ||
      map?.layouts !== "us,ru" || map.variants !== "," ||
      typeof kb.reapply !== "function") return false;
  kb.reapply();
  return true;
})()"""


def repair_xwayland():
    # Only the local Xwayland spawned by this Cinnamon session. Never
    # change settings or guess a layout for an unrelated X server.
    display = os.environ.get("DISPLAY", "")
    if (re.fullmatch(r":\d+", display) and current() == NAME and cinnamon_layout() == "ru"
            and cinnamon_metadata('imports.gi.GLib.getenv("DISPLAY")') == display
            and xwayland_lost_ru()):
        cinnamon_metadata(REPAIR_EVAL)
    return False


def release(*_):
    LOOP.quit()
    return False


def selected(bus, result, on_ready=None):
    try:
        if bus.set_global_engine_async_finish(result) and current() == NAME:
            print("ready", flush=True)
            if on_ready:
                on_ready()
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
            BUS.set_global_engine_async(NAME, 1800, None, selected, schedule_check)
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

    schedule_check = None
    if layout:
        session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        session_bus.signal_subscribe("org.Cinnamon", "org.Cinnamon", "InputSourcesChanged",
                                     "/org/Cinnamon", None, Gio.DBusSignalFlags.NONE, reloaded)

        # IBus may reset on a source change. Wait until both the compositor
        # and engine settle. No X11 round trip on the key-event path.
        if (os.environ.get("XDG_SESSION_TYPE") == "wayland" and os.environ.get("WAYLAND_DISPLAY")
                and os.environ.get("DISPLAY")):
            timer = 0

            def check_map():
                nonlocal timer
                timer = 0
                return repair_xwayland()

            def schedule_check(*_):
                nonlocal timer
                if timer:
                    GLib.source_remove(timer)
                timer = GLib.timeout_add(180, check_map)

            session_bus.signal_subscribe(
                "org.Cinnamon", "org.Cinnamon", "CurrentInputSourceChanged",
                "/org/Cinnamon", None, Gio.DBusSignalFlags.NONE, schedule_check)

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
            bus.set_global_engine_async(NAME, 1800, None, selected, schedule_check)
        else:
            release()

    BUS.connect("global-engine-changed", changed)
    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_ERR, release)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, release)
    try:
        BUS.set_global_engine_async(NAME, 1800, None, selected, schedule_check)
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
