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
    remember_context = engine.remember_context
    expire = engine.expire
    expire_end = engine.expire_end
    watch_end = engine.watch_end
    replace = engine.replace
    do_process_key_event = engine.do_process_key_event
    forget = engine.forget
    finish_word = engine.finish_word
    finish_sentence = engine.finish_sentence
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


class RepairXwayland(unittest.TestCase):
    def setUp(self):
        self.env = {"DISPLAY": ":0"}
        self.os = SimpleNamespace(environ=self.env)
        self.current = Mock(return_value=symbols["NAME"])
        self.layout = Mock(return_value="ru")
        self.meta = Mock(return_value=":0")
        self.lost = Mock(return_value=True)
        self.patch = patch.dict(
            symbols, os=self.os, current=self.current,
            cinnamon_layout=self.layout, cinnamon_metadata=self.meta,
            xwayland_lost_ru=self.lost)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def call(self):
        return symbols["repair_xwayland"]()

    def test_check_after_engine_selection(self):
        bus, ready = Mock(), Mock()
        bus.set_global_engine_async_finish.return_value = True
        with patch.dict(symbols, release=Mock(), print=Mock()):
            self.current.return_value = "xkb:us::eng"
            symbols["selected"](bus, None, ready)
            ready.assert_not_called()
            self.current.return_value = symbols["NAME"]
            symbols["selected"](bus, None, ready)
            ready.assert_called_once_with()

    def test_repairs_matching_local_display_once(self):
        for result in (True, False, None):
            with self.subTest(result=result):
                self.meta.reset_mock()
                self.meta.side_effect = [":0", result]
                self.assertFalse(self.call())
                self.assertEqual(self.meta.call_count, 2)
                self.assertEqual(self.meta.call_args.args, (symbols["REPAIR_EVAL"],))

    def test_nonstandard_or_missing_display_is_rejected_without_queries(self):
        for value in ("", "localhost:0", ":1.0", ":abc", "wayland-0"):
            self.env["DISPLAY"] = value
            with self.subTest(display=value):
                self.meta.reset_mock()
                self.lost.reset_mock()
                self.assertFalse(self.call())
                self.meta.assert_not_called()
                self.lost.assert_not_called()

    def test_unrelated_sessions_and_healthy_layouts_are_unchanged(self):
        cases = (
            ("engine", {"current": Mock(return_value="xkb:us::eng")}),
            ("layout_none", {"cinnamon_layout": Mock(return_value=None)}),
            ("layout_us", {"cinnamon_layout": Mock(return_value="us")}),
            ("different_display",
             {"cinnamon_metadata": Mock(return_value=":7")}),
            ("metadata_failed",
             {"cinnamon_metadata": Mock(return_value=None)}),
            ("healthy",
             {"xwayland_lost_ru": Mock(return_value=False)}),
        )
        for label, overrides in cases:
            meta = overrides.get("cinnamon_metadata", self.meta)
            meta.reset_mock()
            with self.subTest(case=label), patch.dict(symbols, **overrides):
                self.assertFalse(self.call())
                self.assertNotIn((symbols["REPAIR_EVAL"],), [a.args for a in meta.call_args_list])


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
        self.request.return_value = None
        self.assertTrue(c.compose(ord("?"), source["I"].ModifierType.SHIFT_MASK))
        self.assertTrue(c.compose(ord(" "), 0))
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "работает? ")
        self.assertTrue(c.fresh and c.boundary)

    def test_sentence_end_without_a_space(self):
        c = self.client
        for key in (None, source["I"].KEY_Return, source["I"].KEY_KP_Enter):
            with self.subTest(key=key):
                c.pending, c.session, c.boundary = "ghbdtn", "test", True
                self.request.reset_mock()
                c.commit_text.reset_mock()
                c.applied.reset_mock()
                self.request.return_value = ("привет?!", "test")
                for mark in "?!":
                    self.assertTrue(c.compose(ord(mark), source["I"].ModifierType.SHIFT_MASK))
                c.commit_text.assert_not_called()
                self.assertFalse(c.expire() if key is None else c.compose(key, 0))
                self.request.assert_called_once_with(c.app, "space", "ghbdtn?!", "test", "")
                c.commit_text.assert_called_once()
                self.assertEqual(c.commit_text.call_args.args[0].get_text(), "привет?!")
                c.applied.assert_called_once()
                self.assertFalse(c.pending)

    def test_abstain_when_a_period_is_inside_a_domain(self):
        c = self.client
        c.pending = "ghbdtn"
        for key in ".com":
            self.assertTrue(c.compose(ord(key), 0))
        self.assertFalse(c.expire())
        self.request.assert_not_called()
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "ghbdtn.com")

    def test_no_sentence_commit_when_focus_changes_during_lookup(self):
        c = self.client
        c.pending = "ghbdtn."
        self.meta.side_effect = [(c.window, True), (("firefox", 11), True)]
        self.request.return_value = ("привет.", "test")
        c.expire()
        self.assertFalse(c.pending)
        c.commit_text.assert_not_called()
        c.applied.assert_not_called()

    def test_punctuated_initial_preserves_context(self):
        c = self.client
        c.pending = "b,"
        c.hint = ("test", float("inf"), "rre")
        self.request.return_value = ("и,", "test")
        c.expire()
        self.request.assert_called_once_with(c.app, "space", "b,", "test", "rre")
        self.assertEqual(c.commit_text.call_args.args[0].get_text(), "и,")

    def test_direct_end_requires_fresh_matching_surroundings(self):
        c = self.client
        c.proxy, c.pending, c.typed = False, "", 7
        c.delete_surrounding_text = Mock()
        text = source["I"].Text.new_from_string
        before = (text("ghbdtn."), 7, 7)
        self.request.return_value = ("привет.", "test")
        for value, pos, anchor in [("ghbdtn", 6, 6), ("ghbdtn.com", 7, 7),
                                   ("ghbdtn.", 7, 0), ("другое.", 7, 7)]:
            with self.subTest(value=value, pos=pos, anchor=anchor):
                after = (text(value), pos, anchor)
                for sequence in ([after], [before, after]):
                    c.get_surrounding_text.side_effect = sequence
                    self.assertFalse(c.expire_end(7, hash("ghbdtn."), "test"))
                    c.delete_surrounding_text.assert_not_called()
                    c.commit_text.assert_not_called()

    def test_direct_timer_cancelled_on_typing_or_focus_loss(self):
        c = self.client
        c.proxy, c.pending, c.typed = False, "", 6
        c.get_surrounding_text.return_value = (source["I"].Text.new_from_string("ghbdtn"), 6, 6)
        self.request.return_value = ("EN", "test")
        self.assertFalse(c.do_process_key_event(ord("."), 0, 0))
        self.clock.timeout_add.assert_called_once_with(900, c.expire_end, 7, hash("ghbdtn."), "test")
        self.assertFalse(c.do_process_key_event(ord("c"), 0, 0))
        self.clock.source_remove.assert_called_once_with(12)
        self.assertEqual((c.timer, c.typed), (0, 8))
        c.do_focus_out_id(c.path)
        self.assertFalse(c.expire_end(7, hash("ghbdtn."), "test"))
        self.request.assert_called_once_with("firefox", "begin", "", "")
        c.commit_text.assert_not_called()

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
