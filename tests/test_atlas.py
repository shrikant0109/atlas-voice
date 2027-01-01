"""Unit tests for Atlas Voice core logic (cross-platform, no mic/GUI required)."""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from atlas.actions.apps import AppActions
from atlas.actions.files_shell import FileAndShellActions, resolve_path
from atlas.actions.input_ctrl import InputActions, _normalize_key
from atlas.actions.system_ctrl import SystemActions
from atlas.brain import AtlasBrain, build_tool_declarations
from atlas.config import AtlasConfig, load_config
from atlas.fast_commands import FastCommandRouter
from atlas.safety import SafetyGuard, classify_shell_command
from atlas.speech import match_wake_word


class TestWakeWord(unittest.TestCase):
    def test_matches_wake_word_with_trailing_command(self) -> None:
        matched, trailing = match_wake_word("Hey Atlas, open Chrome", ["hey atlas", "atlas"])
        self.assertTrue(matched)
        self.assertEqual(trailing, "open Chrome")

    def test_matches_wake_word_alone(self) -> None:
        matched, trailing = match_wake_word("Hey Atlas", ["hey atlas", "atlas"])
        self.assertTrue(matched)
        self.assertEqual(trailing, "")

    def test_matches_secondary_wake_word(self) -> None:
        matched, trailing = match_wake_word("atlas turn volume up", ["hey atlas", "atlas"])
        self.assertTrue(matched)
        self.assertEqual(trailing, "turn volume up")

    def test_does_not_match_unrelated_speech(self) -> None:
        matched, trailing = match_wake_word("I looked at an atlas map today", ["hey atlas"])
        self.assertFalse(matched)
        self.assertEqual(trailing, "")

    def test_does_not_match_partial_word(self) -> None:
        matched, _ = match_wake_word("atlases are helpful", ["atlas"])
        self.assertFalse(matched)


class TestSafetyClassifier(unittest.TestCase):
    def test_safe_read_only_commands(self) -> None:
        for cmd in ("Get-Date", "ipconfig", "whoami", "dir", "Get-Process", "git status"):
            level, _ = classify_shell_command(cmd)
            self.assertEqual(level, "safe", f"Expected safe for: {cmd}")

    def test_risky_commands_require_confirmation(self) -> None:
        for cmd in (
            "Remove-Item test.txt",
            "Stop-Process -Name chrome",
            "winget install foo",
            "Get-Process | Out-File list.txt",
            "custom_script.ps1",
        ):
            level, _ = classify_shell_command(cmd)
            self.assertEqual(level, "confirm", f"Expected confirm for: {cmd}")

    def test_catastrophic_commands_are_blocked(self) -> None:
        for cmd in ("format C:", "rd /s /q C:\\Windows", "rm -rf /", "diskpart"):
            level, _ = classify_shell_command(cmd)
            self.assertEqual(level, "blocked", f"Expected blocked for: {cmd}")

    def test_safety_guard_denies_without_callback(self) -> None:
        cfg = AtlasConfig()
        guard = SafetyGuard(cfg, confirm_cb=None)
        allowed, _ = guard.check_delete("C:\\test.txt")
        self.assertFalse(allowed)


class TestFastCommandRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = AtlasConfig()
        self.apps = MagicMock()
        self.apps.config = self.cfg
        self.apps.open_app.return_value = {"ok": True, "message": "Opening chrome."}
        self.apps.close_app.return_value = {"ok": True, "message": "Closed chrome."}
        self.apps.web_search.return_value = {"ok": True, "message": "Searching."}
        self.apps.open_url.return_value = {"ok": True, "message": "Opened."}
        self.apps.control_window.return_value = {"ok": True, "message": "Switched."}

        self.inputs = MagicMock()
        self.inputs.type_text.return_value = {"ok": True, "message": "Typed."}

        self.system = MagicMock()
        self.system.set_volume.return_value = {"ok": True, "message": "Volume set to 50%."}
        self.system.change_volume.return_value = {"ok": True, "message": "Volume up."}
        self.system.set_mute.return_value = {"ok": True, "message": "Muted."}
        self.system.set_brightness.return_value = {"ok": True, "message": "Brightness set to 80%."}
        self.system.lock_screen.return_value = {"ok": True, "message": "Laptop locked."}
        self.system.take_screenshot.return_value = {"ok": True, "message": "Screenshot saved."}
        self.system.get_time_and_date.return_value = {"ok": True, "message": "It's 9:00 AM."}
        self.system.get_system_status.return_value = {"ok": True, "battery_percent": 82, "plugged_in": True}

        self.router = FastCommandRouter(self.apps, self.inputs, self.system)

    def test_volume_and_brightness(self) -> None:
        self.assertTrue(self.router.try_handle("set volume to 50 percent").handled)
        self.system.set_volume.assert_called_once_with(50)

        self.assertTrue(self.router.try_handle("volume up").handled)
        self.system.change_volume.assert_called_once_with(12)

        self.assertTrue(self.router.try_handle("mute").handled)
        self.system.set_mute.assert_called_once_with(True)

        self.assertTrue(self.router.try_handle("set brightness to 80").handled)
        self.system.set_brightness.assert_called_once_with(80)

    def test_apps_and_browser(self) -> None:
        self.assertTrue(self.router.try_handle("open chrome").handled)
        self.apps.open_app.assert_called_once_with("chrome")

        self.assertTrue(self.router.try_handle("search youtube for lofi beats").handled)
        self.apps.web_search.assert_called_once_with("lofi beats", engine="youtube")

        self.assertTrue(self.router.try_handle("open github.com").handled)
        self.apps.open_url.assert_called_once_with("github.com")

    def test_dictation_and_controls(self) -> None:
        res = self.router.try_handle("start dictation")
        self.assertTrue(res.handled)
        self.assertEqual(res.control, "dictation_on")

        self.assertTrue(self.router.try_handle("type Hello World!").handled)
        self.inputs.type_text.assert_called_once_with("Hello World!")

        self.assertTrue(self.router.try_handle("please type Follow up").handled)
        self.inputs.type_text.assert_called_with("Follow up")

    def test_complex_command_falls_through_to_gemini(self) -> None:
        res = self.router.try_handle("find my resume PDF from downloads and read the summary")
        self.assertFalse(res.handled)

        res2 = self.router.try_handle("what is on my screen right now")
        self.assertFalse(res2.handled)


class TestToolDeclarationsAndDispatch(unittest.TestCase):
    def test_all_tool_schemas_match_dispatch_signatures(self) -> None:
        cfg = AtlasConfig()
        safety = SafetyGuard(cfg)
        brain = AtlasBrain(
            config=cfg,
            apps=AppActions(cfg, safety),
            inputs=InputActions(),
            system=SystemActions(cfg, safety),
            files_shell=FileAndShellActions(cfg, safety),
        )
        declarations = build_tool_declarations()
        seen_names = set()
        for decl in declarations:
            name = decl["name"]
            self.assertNotIn(name, seen_names, f"Duplicate tool: {name}")
            seen_names.add(name)
            self.assertEqual(decl["type"], "function")
            if name == "look_at_screen":
                continue
            self.assertIn(name, brain._dispatch, f"Tool '{name}' missing from _dispatch")
            sig = inspect.signature(brain._dispatch[name])
            props = decl["parameters"].get("properties", {})
            for param_name in props:
                self.assertIn(
                    param_name,
                    sig.parameters,
                    f"Schema param '{param_name}' missing on {name}({sig})",
                )
            for req in decl["parameters"].get("required", []):
                self.assertIn(req, props, f"Required param '{req}' not declared in properties for {name}")


class TestFileActions(unittest.TestCase):
    def test_write_read_list_search_copy_move_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AtlasConfig()
            safety = SafetyGuard(cfg, confirm_cb=lambda _t, _d: True)
            fs = FileAndShellActions(cfg, safety)

            file_a = Path(tmp) / "hello_atlas.txt"
            self.assertTrue(fs.write_text_file(str(file_a), "Hello Atlas!")["ok"])
            self.assertEqual(fs.read_text_file(str(file_a))["content"], "Hello Atlas!")

            listed = fs.list_directory(tmp)
            self.assertTrue(listed["ok"])
            self.assertEqual(listed["count"], 1)

            found = fs.search_files("hello_atlas", folder=tmp)
            self.assertTrue(found["ok"])
            self.assertEqual(len(found["results"]), 1)

            file_b = Path(tmp) / "copy.txt"
            self.assertTrue(fs.copy_path(str(file_a), str(file_b))["ok"])
            self.assertTrue(file_b.exists())

            file_c = Path(tmp) / "moved.txt"
            self.assertTrue(fs.move_or_rename(str(file_b), str(file_c))["ok"])
            self.assertTrue(file_c.exists())

            self.assertTrue(fs.delete_path(str(file_c), permanent=True)["ok"])
            self.assertFalse(file_c.exists())

    def test_resolve_path_aliases(self) -> None:
        self.assertEqual(resolve_path("desktop"), Path.home() / "Desktop")
        self.assertEqual(resolve_path("downloads"), Path.home() / "Downloads")

    def test_normalize_key_aliases(self) -> None:
        self.assertEqual(_normalize_key("control"), "ctrl")
        self.assertEqual(_normalize_key("windows"), "win")
        self.assertEqual(_normalize_key("return"), "enter")


class TestConfig(unittest.TestCase):
    def test_load_config_reads_project_json(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg.gemini_model, "gemini-3.5-flash-lite")
        self.assertIn("hey atlas", cfg.wake_words)
        self.assertIn("chrome", cfg.app_aliases)
        self.assertIn("hey argon", cfg.wake_words)
        self.assertEqual(cfg.push_to_talk_hotkey, "f9")
        self.assertEqual(cfg.stt_engine, "google")

    def test_fast_thinking_levels(self) -> None:
        self.assertEqual(AtlasBrain._fast_gen_config("gemini-3.5-flash-lite")["thinking_level"], "minimal")
        self.assertEqual(AtlasBrain._fast_gen_config("gemini-4-hydrogen")["thinking_level"], "low")
        self.assertEqual(AtlasBrain._fast_gen_config("gemini-helium")["thinking_level"], "low")


class TestSpokenFeedback(unittest.TestCase):
    def test_friendly_action_phrases(self) -> None:
        from atlas.app import _friendly_action_phrase

        self.assertEqual(_friendly_action_phrase("open_app(app_name='chrome')"), "Opening chrome.")
        self.assertEqual(_friendly_action_phrase("close_app(app_name='notepad')"), "Closing notepad.")
        self.assertEqual(_friendly_action_phrase("web_search(query='weather')"), "Searching for weather.")
        self.assertEqual(_friendly_action_phrase("look_at_screen()"), "Looking at your screen.")
        self.assertEqual(_friendly_action_phrase("take_screenshot()"), "Taking a screenshot.")

    def test_expand_wake_words_includes_argon_variants(self) -> None:
        from atlas.speech import expand_wake_words

        expanded = expand_wake_words(["hey argon", "argon"])
        self.assertIn("hey argon", expanded)
        self.assertIn("hey are gone", expanded)


class TestWhatsAppAssistant(unittest.TestCase):
    def test_fast_router_matches_whatsapp_phrases(self) -> None:
        cfg = AtlasConfig()
        apps = MagicMock()
        apps.config = cfg
        router = FastCommandRouter(apps, MagicMock(), MagicMock())
        for phrase in (
            "read whatsapp",
            "check my whatsapp",
            "what is he saying on whatsapp",
            "reply on whatsapp chat",
        ):
            res = router.try_handle(phrase)
            self.assertTrue(res.handled, phrase)
            self.assertEqual(res.control, "whatsapp_reply_flow", phrase)

    def test_send_reply_requires_confirmation(self) -> None:
        from atlas.actions.whatsapp import WhatsAppActions

        cfg = AtlasConfig()
        safety = SafetyGuard(cfg, confirm_cb=lambda _t, _d: False)
        apps = MagicMock()
        inputs = MagicMock()
        system = MagicMock()
        wa = WhatsAppActions(cfg, safety, apps, inputs, system)

        res = wa.send_reply("I'll be there soon", recipient="Rahul", input_x=900, input_y=900)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("cancelled"))
        inputs.type_text.assert_not_called()

    def test_send_reply_sends_after_confirmation(self) -> None:
        from atlas.actions.whatsapp import WhatsAppActions

        cfg = AtlasConfig()
        safety = SafetyGuard(cfg, confirm_cb=lambda _t, _d: True)
        apps = MagicMock()
        inputs = MagicMock()
        inputs.get_screen_and_mouse_info.return_value = {"ok": True, "screen_width": 1920, "screen_height": 1080}
        inputs.mouse_click.return_value = {"ok": True}
        inputs.type_text.return_value = {"ok": True}
        system = MagicMock()
        wa = WhatsAppActions(cfg, safety, apps, inputs, system)

        res = wa.send_reply("Yes, see you at 8", recipient="Rahul", input_x=1100, input_y=960)
        self.assertTrue(res["ok"])
        inputs.mouse_click.assert_called_once_with(x=1100, y=960, button="left", clicks=1)
        inputs.type_text.assert_called_once_with("Yes, see you at 8", press_enter=True, use_clipboard=True)


class TestUIServer(unittest.TestCase):
    def test_serves_html_and_state_and_commands(self) -> None:
        import json
        import urllib.request
        from atlas.ui_server import ArgonUIServer

        received = []
        focus_events = []
        srv = ArgonUIServer(
            get_meta=lambda: {
                "assistant_name": "Argon",
                "hotkey": "f9",
                "wake_words": ["hey argon", "argon"],
                "gemini_model": "gemini-3.5-flash-lite",
                "stt_engine": "google",
                "language": "en-IN",
                "tts_enabled": True,
                "paused": False,
                "dictating": False,
                "has_api_key": True,
                "has_vosk": True,
            },
            on_listen=lambda: received.append("listen"),
            on_command=lambda txt: received.append(f"cmd:{txt}"),
            on_confirm=lambda ok: received.append(f"confirm:{ok}"),
            on_toggle=lambda t: received.append(f"toggle:{t}"),
            on_test_voice=lambda: received.append("test_voice"),
            on_reset_context=lambda: received.append("reset"),
            on_rename=lambda name: {"ok": True, "name": name},
            on_update_settings=lambda body: {"ok": True, "updated": list(body.keys())},
            on_quit=lambda: received.append("quit"),
            on_ui_focus=lambda f: focus_events.append(f),
            port=0,
        )
        url = srv.start()
        try:
            html = urllib.request.urlopen(url + "/").read().decode("utf-8")
            self.assertIn("ARGON", html)
            self.assertIn("orbCanvas", html)
            self.assertIn("waveCanvas", html)
            self.assertIn("btn-float-popup", html)

            srv.set_transcript("open chrome")
            srv.set_reply("Opening chrome.")
            state = json.loads(urllib.request.urlopen(url + "/api/state").read().decode("utf-8"))
            self.assertEqual(state["assistant_name"], "Argon")
            self.assertEqual(len(state["messages"]), 2)
            self.assertIn("system", state)

            req = urllib.request.Request(
                url + "/api/command",
                data=json.dumps({"text": "open chrome"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            resp = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
            self.assertTrue(resp["ok"])

            req_focus = urllib.request.Request(
                url + "/api/ui_focus",
                data=json.dumps({"focused": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            resp_focus = json.loads(urllib.request.urlopen(req_focus).read().decode("utf-8"))
            self.assertTrue(resp_focus["ok"])
            self.assertFalse(resp_focus["focused"])

            req_pop = urllib.request.Request(
                url + "/api/popout",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            resp_pop = json.loads(urllib.request.urlopen(req_pop).read().decode("utf-8"))
            self.assertTrue(resp_pop["ok"])

            mobile_html = urllib.request.urlopen(url + "/mobile").read().decode("utf-8")
            self.assertIn("PHONE", mobile_html)
            self.assertIn("mic-btn", mobile_html)

            self.assertIn("phone_link", state)
            self.assertTrue(state["phone_link"].get("pin"))

            req_pin = urllib.request.Request(
                url + "/api/new_pin",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            resp_pin = json.loads(urllib.request.urlopen(req_pin).read().decode("utf-8"))
            self.assertTrue(resp_pin["ok"])
            self.assertEqual(len(resp_pin["pin"]), 6)
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
