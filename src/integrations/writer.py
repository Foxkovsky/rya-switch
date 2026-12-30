"""Opt-in LibreOffice Writer adapter for a single trusted local ODT."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import threading
import time
import uuid
import zipfile

try:
    import uno
    import unohelper
    from com.sun.star.awt import XFocusListener, XKeyHandler
    from com.sun.star.beans import PropertyValue
    from com.sun.star.connection import NoConnectException
    from com.sun.star.util import XModifyListener
except ImportError:
    sys.exit("Для подключения Writer нужны LibreOffice Writer и python3-uno.")


def key(name):
    return uno.getConstantByName("com.sun.star.awt.Key." + name)


SPACE, CONVERT, UNDO = key("SPACE"), key("J"), key("K")
CHORD = sum(uno.getConstantByName("com.sun.star.awt.KeyModifier." + name)
            for name in ("SHIFT", "MOD1", "MOD2"))


def bridge(action, **request):
    # Never include document text or titles in argv or diagnostics.
    result = sp.run([os.environ["LAYOUT_SWITCHER_BIN"], "bridge", "writer", action],
                    input=json.dumps(request, ensure_ascii=False).encode(), stdout=sp.PIPE,
                    stderr=sp.DEVNULL, timeout=1.5, check=True)
    reply = json.loads(result.stdout)
    if reply.get("ok") is True and reply.get("source") in ("EN", "RU") \
            and reply.get("layout") in ("EN", "RU") and reply.get("epoch"):
        return reply
    return None


def plain(cursor):
    # Reject fields, tables, hidden/protected sections and mixed formatting.
    if (cursor.TextField is not None or cursor.TextTable is not None
            or cursor.TextFrame is not None or cursor.TextSection is not None
            or cursor.CharHidden is not False or cursor.HyperLinkURL != ""):
        return False
    return all(cursor.getPropertyState(name).value != "AMBIGUOUS_VALUE"
               for name in ("CharHidden", "CharStyleName", "CharWeight", "CharPosture",
                            "CharColor", "CharUnderline", "HyperLinkURL"))


def body_range(doc, controller):
    view = controller.ViewCursor
    selection = controller.Selection
    if selection.Count != 1 or view.Text != doc.Text:
        return None
    item = selection.getByIndex(0)
    if (item.Text != doc.Text or doc.Text.compareRegionStarts(item, view) != 0
            or doc.Text.compareRegionEnds(item, view) != 0):
        return None
    return doc.Text.createTextCursorByRange(item)


def previous_word(doc, cursor, manual):
    # Read a bounded prefix. Do not edit the middle of a word or cross a
    # paragraph boundary. The original separator stays outside a manual edit.
    right = doc.Text.createTextCursorByRange(cursor.End)
    if right.goRight(1, True) and not right.String.isspace():
        return None
    prefix = doc.Text.createTextCursorByRange(cursor.Start)
    prefix.goLeft(161, True)
    match = re.search(r"(?<!\S)(\S{1,128})( {0,32})\Z", prefix.String)
    if not match or (not manual and match[2]):
        return None
    word, spaces = match.groups()
    if not cursor.goLeft(len(word + spaces), True) or cursor.String != word + spaces:
        return None
    return word, spaces


class Writer(unohelper.Base, XKeyHandler, XFocusListener, XModifyListener):
    def __init__(self, desktop, toolkit, doc):
        self.desktop, self.toolkit, self.doc = desktop, toolkit, doc
        self.controller = doc.CurrentController
        self.frame = self.controller.Frame
        self.url = doc.URL
        self.done = threading.Event()
        self.last = self.source = None
        self.busy = False
        doc.addModifyListener(self)
        self.controller.addKeyHandler(self)

    def disposing(self, event):
        self.last = None
        if event.Source == self.doc or event.Source == self.controller:
            self.done.set()

    def modified(self, event):
        self.last = None

    def focusLost(self, event):
        self.last = None

    def focusGained(self, event):
        pass

    def active(self, event, title):
        return (event.Source.hasFocus() and self.frame.isActive()
                and self.toolkit.ActiveTopWindow == self.frame.ContainerWindow
                and self.desktop.CurrentFrame == self.frame
                and self.desktop.CurrentComponent == self.doc
                and self.doc.CurrentController == self.controller
                and not self.doc.isReadonly() and not self.doc.RecordChanges
                and self.doc.URL == self.url and self.frame.Title == title
                and self.doc.DrawPage.Forms.Count == 0 and self.doc.DrawPage.Count == 0
                and not self.doc.TextFields.createEnumeration().hasMoreElements())

    def still_here(self, event, title, cursor, value, selected):
        if not self.active(event, title) or cursor.String != value or not plain(cursor):
            return False
        here = body_range(self.doc, self.controller)
        return (here is not None and here.isCollapsed() != selected
                and self.doc.Text.compareRegionEnds(cursor, here) == 0
                and (not selected or self.doc.Text.compareRegionStarts(cursor, here) == 0))

    def keyPressed(self, event):
        previous, self.last = self.last, None
        auto = event.KeyCode == SPACE and event.Modifiers == 0
        if self.busy or not (auto or event.Modifiers == CHORD and event.KeyCode in (CONVERT, UNDO)):
            return False
        self.busy = True
        self.wrote = False
        try:
            return self.handle(event, auto, previous)
        except Exception:
            # A disposed document, unavailable bridge or unsupported UNO field
            # must leave normal editing available. Never log editor exceptions.
            self.last = None
            return self.wrote
        finally:
            self.busy = False

    def keyReleased(self, event):
        return False

    def handle(self, event, auto, previous):
        title = self.frame.Title
        if not self.active(event, title):
            return False
        initial = bridge("check", title=title)
        if not initial:
            return False
        cursor = body_range(self.doc, self.controller)
        if cursor is None or not plain(cursor):
            return False
        if self.source is None:
            self.source = event.Source
            self.source.addFocusListener(self)
        if event.Source != self.source:
            return False
        selected = not cursor.isCollapsed()
        undo = event.KeyCode == UNDO
        if undo:
            if not previous:
                return False
            marker, old, new, was_selected, source, layout, epoch = previous
            if (selected != was_selected or self.doc.Text.compareRegionEnds(marker, cursor) != 0
                    or not selected and not cursor.goLeft(len(old), True)):
                return False
        else:
            if selected:
                if auto:
                    return False
                bound = self.doc.Text.createTextCursorByRange(cursor.Start)
                if bound.goRight(1024, False) and self.doc.Text.compareRegionEnds(bound, cursor) > 0:
                    return False
                word, tail, action = cursor.String, "", "selection"
            else:
                found = previous_word(self.doc, cursor, not auto)
                if not found:
                    return False
                word, tail = found
                action = "auto" if auto else "word"
            if not word or not word.isprintable() or not plain(cursor):
                return False
            decision = bridge(action, text=word, title=title)
            if not decision or decision["text"] == word:
                return False
            old = word + tail
            new = decision["text"] + (" " if auto else tail)
            source, layout, epoch = decision["source"], decision["layout"], decision["epoch"]

        if not new.isprintable() or not 1 <= len(new) <= 1024:
            return False
        state = bridge("check", title=title)
        # Cinnamon can acknowledge the previous request between the first
        # check and Ctrl+Alt+Shift+K. Require its confirmed group before undo.
        if undo and state and state["epoch"] == epoch and state["source"] != source:
            for _ in range(3):
                time.sleep(.045)
                state = bridge("check", title=title)
                if not state or state["epoch"] != epoch or state["source"] == source:
                    break
        if (not state or state["epoch"] != epoch or initial["epoch"] != epoch
                or state["source"] != source or not undo and initial != state):
            return False
        if not self.still_here(event, title, cursor, old, selected):
            return False
        # One UNO replacement, without dispatching Paste, temporary clipboard
        # contents, synthesized keys, global handlers or automatic document saves.
        cursor.String = new
        self.wrote = True
        if cursor.String != new or not self.active(event, title):
            return True
        view = self.controller.ViewCursor
        if selected:
            view.gotoRange(cursor.Start, False)
        view.gotoRange(cursor.End, selected)
        if not self.still_here(event, title, cursor, new, selected):
            return True
        if layout != source and not bridge("switch", title=title, source=source,
                                           layout=layout, epoch=epoch):
            layout = source
        if not undo:
            self.last = (cursor.End, new, old + (" " if auto else ""), selected,
                         layout, source, epoch)
        return True


def connect(pipe, process):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local)
    for _ in range(200):
        if process.poll() is not None:
            break
        try:
            return resolver.resolve("uno:" + pipe)
        except NoConnectException:
            time.sleep(.1)
    raise RuntimeError("Не удалось подключиться к локальному процессу Writer.")


def main(path):
    binary = Path(os.environ["LAYOUT_SWITCHER_BIN"])
    if not binary.is_absolute() or not binary.is_file():
        raise RuntimeError("Не найден исполняемый файл Layout Switcher.")
    if path.suffix.lower() != ".odt" or not path.is_file() or path.is_symlink():
        raise RuntimeError("Выберите локальный документ Writer в формате ODT.")
    with zipfile.ZipFile(path) as archive:
        if archive.read("mimetype") != b"application/vnd.oasis.opendocument.text":
            raise RuntimeError("Требуется документ OpenDocument Text.")
    name = "ls" + uuid.uuid4().hex
    pipe = "pipe,name=" + name + ";urp;StarOffice.ComponentContext"
    with tempfile.TemporaryDirectory(prefix="layout-writer-") as root:
        profile = (Path(root).resolve() / "profile").as_uri()
        command = ["/usr/bin/libreoffice", "-env:UserInstallation=" + profile,
                   "--invisible", "--norestore", "--nologo", "--nofirststartwizard", "--accept=" + pipe]
        env = dict(os.environ, SAL_USE_VCLPLUGIN="gtk3", TMPDIR=root)
        env.pop("GTK_MODULES", None)
        process = sp.Popen(command, env=env, stdin=sp.DEVNULL)
        desktop = None
        try:
            context = connect(pipe, process)
            # Linux OSL uses an AF_UNIX pathname. Close the rendezvous point
            # as soon as our connection exists, retaining only this channel.
            endpoint = Path(f"/tmp/OSL_PIPE_{os.getuid()}_{name}")
            try:
                info = endpoint.lstat()
                if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                    endpoint.unlink()
            except FileNotFoundError:
                pass
            def create(service):
                return context.ServiceManager.createInstanceWithContext(service, context)
            desktop = create("com.sun.star.frame.Desktop")
            options = dict(Hidden=False, Silent=True, MacroExecutionMode=0, UpdateDocMode=0)
            props = tuple(PropertyValue(k, 0, v, 0) for k, v in options.items())
            doc = desktop.loadComponentFromURL(path.resolve().as_uri(), "_blank", 0, props)
            if not doc or not doc.supportsService("com.sun.star.text.TextDocument"):
                raise RuntimeError("Не удалось открыть документ для редактирования.")
            if doc.isReadonly() or Path(uno.fileUrlToSystemPath(doc.URL)).resolve() != path.resolve():
                if not doc.isModified():
                    doc.close(True)
                raise RuntimeError("Открыт другой документ или разрешено только чтение.")
            handler = Writer(desktop, create("com.sun.star.awt.Toolkit"), doc)
            print("Layout Switcher · Writer готов", file=sys.stderr, flush=True)
            while process.poll() is None and not handler.done.wait(.4):
                pass
        finally:
            if desktop is not None and process.poll() is None:
                try:
                    if not desktop.Components.hasElements():
                        desktop.terminate()
                except Exception:
                    pass
            if desktop is None and process.poll() is None:
                process.terminate()
            process.wait()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Укажите один доверенный файл .odt.")
    try:
        main(Path(sys.argv[1]))
    except Exception:
        sys.exit("Не удалось подключить Writer. Проверьте локальный ODT и установку python3-uno.")
