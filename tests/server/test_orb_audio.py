"""Regression tests for microphone release and standalone Orbit voice."""

from __future__ import annotations

import json
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np


class _Mouth:
    def __init__(self) -> None:
        self.speaking = False
        self.last_spoke = 0.0
        self.said: list[str] = []

    def stop(self) -> None:
        pass

    def say(self, text: str) -> None:
        self.said.append(text)


class _App:
    def __init__(self) -> None:
        self.s = {
            "listening": True,
            "meeting_mode": False,
            "mic": "",
            "follow_up_s": 8,
            "pause_s": 1.1,
        }
        self.mouth = _Mouth()
        self.hud_listening = False
        self.audio_playing = False
        self.done = False
        self.state = "idle"

    def set_state(self, state: str) -> None:
        self.state = state


def test_ears_pause_state_closes_for_paused_states() -> None:
    from ultron import ultron_desktop as desktop

    app = _App()
    ears = desktop.Ears(app)
    assert ears._pause_state() is None

    app.s["listening"] = False
    assert ears._pause_state() == "paused"
    app.s["listening"] = True

    app.s["meeting_mode"] = True
    assert ears._pause_state() == "paused"
    app.s["meeting_mode"] = False

    app.hud_listening = True
    assert ears._pause_state() == "paused"
    app.hud_listening = False

    app.mouth.speaking = True
    assert ears._pause_state() == "speaking"
    app.mouth.speaking = False

    app.audio_playing = True
    assert ears._pause_state() is None  # built-in mic stays on during media
    ears._uses_wireless_mic = True
    assert ears._pause_state() == "paused"


def test_quiet_microphone_audio_is_boosted_for_wake_detection() -> None:
    from ultron import ultron_desktop as desktop

    quiet = np.zeros(16000, dtype=np.float32)
    quiet[1000:5000] = 0.02 * np.sin(np.arange(4000, dtype=np.float32) * 0.2)
    boosted = desktop._boost_audio(quiet)
    assert float(np.max(np.abs(boosted))) > 0.8
    assert np.allclose(boosted[0], 0.0)

    loud = np.linspace(-0.6, 0.6, 100, dtype=np.float32)
    loud_boosted = desktop._boost_audio(loud)
    assert abs(float(np.max(np.abs(loud_boosted))) - 0.9) < 1e-5
    assert np.allclose(loud_boosted / loud_boosted[-1], loud / loud[-1])

    silent = np.zeros(100, dtype=np.float32)
    assert np.allclose(desktop._boost_audio(silent), silent)


def test_ears_closes_mic_during_media_and_reopens(monkeypatch) -> None:
    from ultron import ultron_desktop as desktop

    app = _App()
    ears = desktop.Ears(app)
    opened = threading.Event()
    closed = threading.Event()
    counts = {"opens": 0, "closes": 0}

    class FakeInputStream:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            counts["opens"] += 1
            opened.set()
            closed.clear()
            return self

        def __exit__(self, *_exc) -> bool:
            counts["closes"] += 1
            closed.set()
            return False

        def read(self, frames: int):
            time.sleep(0.005)
            return np.zeros((frames, 1), dtype=np.int16), None

    fake_sd = SimpleNamespace(
        InputStream=FakeInputStream,
        query_devices=lambda *_a, **_k: {"name": "Headset (Bose QC Ultra)"},
    )
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setattr(desktop, "pick_mic", lambda _wanted: None)
    monkeypatch.setattr(desktop, "meeting_mode", lambda: False)
    monkeypatch.setattr(desktop.Ears, "_models", lambda _self: (object(), object()))

    thread = threading.Thread(target=ears.run, daemon=True)
    thread.start()
    try:
        assert opened.wait(3.0), "microphone stream did not open"
        opened.clear()
        app.audio_playing = True
        assert closed.wait(3.0), "microphone stream did not close during media"
        assert counts["closes"] == 1

        closed.clear()
        app.audio_playing = False
        assert opened.wait(3.0), "microphone stream did not reopen after media"
        assert counts["opens"] >= 2
    finally:
        app.done = True
        thread.join(3.0)
    assert not thread.is_alive()
    assert counts["closes"] >= counts["opens"] - 1


def test_orbit_voice_app_syncs_controls_and_state(tmp_path, monkeypatch) -> None:
    from ultron import ultron_desktop as desktop
    from ultron import ultron_orbit as orbit

    class FakeMouth:
        def __init__(self, settings: dict) -> None:
            self.s = settings
            self.speaking = False
            self.last_spoke = 0.0
            self.said: list[str] = []

        def stop(self) -> None:
            pass

        def say(self, text: str) -> None:
            self.said.append(text)

    class FakeBrain:
        def __init__(self, mouth) -> None:
            self.mouth = mouth

    class FakeEars:
        def __init__(self, app) -> None:
            self.app = app

    monkeypatch.setattr(
        desktop,
        "load_settings",
        lambda: {"listening": False, "meeting_mode": True, "audio_playing": True},
    )
    monkeypatch.setattr(desktop, "Mouth", FakeMouth)
    monkeypatch.setattr(desktop, "Brain", FakeBrain)
    monkeypatch.setattr(desktop, "Ears", FakeEars)

    controller = orbit.OrbitController(
        api="http://127.0.0.1:9",
        state_path=tmp_path / "orbit_state.json",
        cmd_path=tmp_path / "orbit_cmd.json",
        desktop_path=tmp_path / "desktop.json",
    )
    controller.controls = {
        "listening": True,
        "meeting_mode": False,
        "audio_playing": False,
        "music_playing": False,
        "power_mode": "auto",
    }
    voice = orbit._OrbitVoiceApp(controller)
    assert isinstance(voice.mouth, FakeMouth)
    assert isinstance(voice.brain, FakeBrain)
    assert voice.brain.mouth is voice.mouth
    assert isinstance(voice.ears, FakeEars)
    assert voice.ears.app is voice
    assert voice.s["listening"] is True
    assert voice.s["meeting_mode"] is False
    assert voice.audio_playing is False

    controller.voice = voice
    controller.controls["listening"] = False
    controller.controls["meeting_mode"] = True
    controller.audio_playing = True
    controller.hud_listening = True
    controller._sync_voice()
    assert voice.s["listening"] is False
    assert voice.s["meeting_mode"] is True
    assert voice.audio_playing is True
    assert voice.hud_listening is True

    controller.controls["listening"] = True
    controller.controls["meeting_mode"] = False
    voice.set_state("thinking")
    assert controller.state()["state"] == "thinking"
    controller.controls["meeting_mode"] = True
    assert controller.state()["state"] == "paused"


def test_orbit_start_uses_voice_only_without_desktop_app(tmp_path, monkeypatch) -> None:
    from ultron import ultron_orbit as orbit

    created: list[object] = []
    threads: list[object] = []

    class FakeVoice:
        def __init__(self, controller) -> None:
            self.controller = controller
            self.ears = SimpleNamespace(run=lambda: None)
            created.append(self)

    class FakeThread:
        def __init__(self, target, daemon=None, name=None) -> None:
            self.target = target
            self.daemon = daemon
            self.name = name
            self.started = False
            threads.append(self)

        def start(self) -> None:
            self.started = True

    def make_controller() -> orbit.OrbitController:
        return orbit.OrbitController(
            api="http://127.0.0.1:9",
            state_path=tmp_path / "orbit_state.json",
            cmd_path=tmp_path / "orbit_cmd.json",
            desktop_path=tmp_path / "desktop.json",
        )

    monkeypatch.setattr(orbit, "_OrbitVoiceApp", FakeVoice)
    monkeypatch.setattr(
        orbit,
        "threading",
        SimpleNamespace(
            Thread=FakeThread, Event=threading.Event, Lock=threading.Lock
        ),
    )

    monkeypatch.setattr(orbit, "_desktop_app_running", lambda: False)
    controller = make_controller()
    controller.start()
    assert controller.voice is created[0]
    assert len(threads) == 2
    assert all(t.started for t in threads)
    assert any(t.target == controller.voice.ears.run for t in threads)

    created.clear()
    threads.clear()
    monkeypatch.setattr(orbit, "_desktop_app_running", lambda: True)
    desktop_controller = make_controller()
    desktop_controller.start()
    assert desktop_controller.voice is None
    assert len(threads) == 1
    assert threads[0].target == desktop_controller._run


def test_native_orb_heartbeat_hides_web_orb(tmp_path, monkeypatch) -> None:
    from ultron import quick_controls

    path = tmp_path / "native_orb.json"
    monkeypatch.setattr(quick_controls, "NATIVE_ORB_FILE", path)
    assert quick_controls.native_orb_active() is False
    quick_controls.touch_native_orb("desktop")
    assert quick_controls.native_orb_active() is True
    path.write_text(json.dumps({"source": "desktop", "at": time.time() - 10}))
    assert quick_controls.native_orb_active() is False
