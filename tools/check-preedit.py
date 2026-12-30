"""Deterministic IBus callback tests. No daemon, window or input device."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


source = runpy.run_path(str(Path(__file__).resolve().parents[1] / "src/ibus.py"),
                        run_name="layout_switcher_test")
engine = source["Engine"]
symbols = engine.focused.__globals__


class Client:
    # Bind the actual callbacks without opening an IBus connection.
    composing = engine.composing
    clear = engine.clear
    do_reset = engine.do_reset
    do_disable = engine.do_disable
    do_focus_out_id = engine.do_focus_out_id
    focused = engine.focused
    compose = engine.compose
    expire = engine.expire
    forget = engine.forget
    finish_word = engine.finish_word
    request_context = engine.request_context
    caps = source["I"].Capabilite.SURROUNDING_TEXT
    path = "/test"
    app = "firefox"
    window = app, 4
    pending = "ghb"
    session = "test"
    timer = 0
    typed = 3
    proxy = safe = boundary = True
    selected_all = False
    fresh = True
    hint = None
    span = None


class Composition(unittest.TestCase):
    def test_only_script_markers_for_short_words(self):
        classify = source["recent_scripts"]
        self.assertEqual(classify("я работаю в codex "), "rre")
        self.assertEqual(classify("функция кнопка function "), "xxx")
        for phrase in ("я пишу a ", "мой выбор plan ", "я пишу class ", "тут план ", "я пишу x+y "):
            self.assertEqual(classify(phrase)[-1], "x")
        c = self.client
        c.pending = "b"
        c.hint = ("test", float("inf"), "rre")
        self.request.return_value = ("и", "test")
        c.applied = Mock()
        self.assertTrue(c.compose(ord(" "), 0))
        self.request.assert_called_once_with(c.app, "space", "b", "test", "rre")
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "и ")
        self.assertEqual(c.hint[2], "rer")
        c.do_focus_out_id(c.path)
        self.assertIsNone(c.hint)
        self.assertLessEqual(engine.last_hint[4], source["time"].monotonic() + .5)
        self.assertIsNone(engine.reconnected_hint)
        engine.last_hint = None

    def test_context_does_not_survive_timeout_reset_or_navigation(self):
        c = self.client
        for kind in ("timeout", "reset", "tab", "arrow", "shortcut"):
            c.pending = "a"
            c.hint = ("test", float("inf"), "rr")
            if kind == "timeout":
                c.expire()
            elif kind == "reset":
                c.do_reset()
            else:
                c.pending = ""
                key = {"tab": source["I"].KEY_Tab, "arrow": source["I"].KEY_Left,
                       "shortcut": ord("v")}[kind]
                c.compose(key, source["I"].ModifierType.CONTROL_MASK if kind == "shortcut" else 0)
            self.assertIsNone(c.hint, kind)
            self.assertFalse(c.fresh, kind)

    def test_punctuation_and_word_shape(self):
        self.assertEqual(source["WORD"].search("текст ЭотЭ?")[1], "ЭотЭ?")
        self.assertIsNone(source["WORD"].search("текст «от»!"))
        self.assertIsNone(source["WORD"].search("file.early«от»!"))

    def test_wait_for_second_word_or_keep_literal_on_timeout(self):
        c = self.client
        c.pending = "b"
        self.request.return_value = ("", "test")
        self.assertTrue(c.compose(ord(" "), 0))
        c.commit_text.assert_not_called()
        self.assertEqual(c.pending, "b ")
        self.clock.timeout_add.assert_called_once_with(2000, c.expire)
        c.expire()
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "b ")
        self.request.assert_called_once()

    def test_closing_quote_finishes_without_extra_space(self):
        c = self.client
        c.pending = "Эя напишу в кавычках"
        expected = '"я напишу в кавычках"'
        self.request.return_value = (expected, "test")
        self.assertTrue(c.compose(0x01000000 | ord("Э"), source["I"].ModifierType.SHIFT_MASK))
        self.request.assert_called_once_with(c.app, "space", "Эя напишу в кавычкахЭ", "test")
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), expected)
        self.assertFalse(c.pending)

    def test_begin_after_a_russian_question(self):
        c = self.client
        c.pending = "работает"
        self.assertFalse(c.compose(ord("?"), source["I"].ModifierType.SHIFT_MASK))
        self.assertFalse(c.compose(ord(" "), 0))
        self.assertTrue(c.fresh and c.boundary)

    def test_letter_keys_in_surrounding_text(self):
        for word in ("hf,jnftn", "lj;lm", "[kt,", "'nj", "vj;yj", "привет", "hello"):
            self.assertEqual(source["WORD"].search("x " + word)[1], word)
        for token in ("user@ghbdtn", "/ghbdtn", "a=ghbdtn", "x1ghbdtn", "a" * 65):
            self.assertIsNone(source["WORD"].search(token))

    def setUp(self):
        self.client = c = Client()
        c.commit_text = Mock()
        c.update_preedit_text = Mock()
        c.update_preedit_text_with_mode = Mock()
        c.applied = Mock()
        c.get_surrounding_text = Mock()
        self.meta = Mock(return_value=(c.window, True))
        self.clock = SimpleNamespace(timeout_add=Mock(return_value=12), source_remove=Mock())
        self.bus = SimpleNamespace(current_input_context=Mock(return_value=c.path))
        self.request = Mock()
        overrides = patch.dict(symbols, BUS=self.bus, GLib=self.clock,
                               cinnamon_window=self.meta, request=self.request)
        overrides.start()
        self.addCleanup(overrides.stop)

    def test_reset_cancels_pending_firefox_word(self):
        c = self.client
        c.timer = 12
        c.do_reset()
        self.clock.source_remove.assert_called_once_with(12)
        c.expire()
        c.commit_text.assert_not_called()
        self.assertEqual((c.typed, c.pending, c.session), (0, "", ""))

    def test_direct_firefox_keeps_only_the_length_and_checked_span(self):
        c = self.client
        c.proxy = False
        span = c.span = (2, hash("d "), 4, 2, "test")
        c.do_reset()
        self.assertEqual(c.span, span)
        c.do_focus_out_id(c.path)
        self.assertIsNone(c.span)
        self.assertEqual(c.typed, 0)
        c.get_surrounding_text.assert_called_once()

    def test_direct_firefox_keeps_length_without_span(self):
        c = self.client
        c.proxy = False
        c.do_reset()
        self.assertEqual((c.typed, c.pending, c.session), (3, "", ""))
        c.get_surrounding_text.assert_called_once()

    def test_timeout_preserves_literal_prefix(self):
        c = self.client
        self.meta.side_effect = [None, None, (c.window, True)]
        c.expire()
        self.clock.timeout_add.assert_called_once_with(80, c.expire, False)
        c.expire(False)
        c.commit_text.assert_called_once()
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "ghb")
        self.assertFalse(c.boundary)
        self.request.assert_not_called()

    def test_key_during_retry_finishes_old_word_first(self):
        c = self.client
        self.meta.side_effect = [None, None, (c.window, True)]
        c.expire()
        self.assertFalse(c.compose(ord("d"), 0))
        self.clock.source_remove.assert_called_once_with(12)
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "ghb")
        self.assertFalse(c.boundary)
        self.request.assert_not_called()

    def test_no_late_commit_after_focus_out(self):
        c = self.client
        self.meta.return_value = None
        c.expire()
        c.do_focus_out_id(c.path)
        self.clock.source_remove.assert_called_once_with(12)
        c.expire(False)
        c.commit_text.assert_not_called()

    def test_no_commit_to_different_window_or_private_field(self):
        for value in [(("firefox", 5), True), (self.client.window, False), None]:
            with self.subTest(value=value):
                c = self.client
                c.pending = "ghb"
                self.meta.return_value = value
                c.expire(False)
                self.assertEqual(c.pending, "")
                c.commit_text.assert_not_called()
                self.clock.timeout_add.assert_not_called()
                self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
