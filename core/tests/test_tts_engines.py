"""Voices: the catalogue, the engines' text splitting, and the optional Scottish/Irish voices'
speech server (tested against a stand-in server, since the real one needs a GPU and 9 GB)."""

from __future__ import annotations

import sys
import textwrap
import threading

import numpy as np
import pytest

from companion.voice import accents, catalog
from companion.voice.engines import pieces


# ---------------------------------------------------------------- catalogue
def test_catalogue_leads_with_the_natural_voices_and_has_no_duplicates():
    rows = catalog.listing()
    ids = [r["id"] for r in rows]
    assert ids[0] == "kokoro:bf_emma" and len(ids) == len(set(ids))
    assert all(r["natural"] for r in rows[:8])
    accent_rows = [r for r in rows if r["engine"] == "chatterbox"]
    assert {r["accent"] for r in accent_rows} == {"Scottish", "Irish"}
    assert all("available" in r and "why" in r for r in accent_rows)
    assert {r["size_mb"] for r in rows if r["engine"] == "kokoro"} == {350}


@pytest.mark.parametrize("voice, engine", [
    ("kokoro:bf_emma", "kokoro"), ("cbx:irish_male", "chatterbox"), ("en_GB-alba-medium", "piper")])
def test_engine_of(voice, engine):
    assert catalog.engine_of(voice) == engine


def test_known_voices_only():
    assert catalog.is_known_voice("kokoro:bm_george") and catalog.is_known_voice("cbx:scottish_female")
    assert catalog.is_known_voice("en_US-ryan-medium")
    for bad in ("en_US-nobody-medium", "cbx:welsh_female", "kokoro:..\\x", "../evil", "a/b", 5):
        assert not catalog.is_known_voice(bad)


def test_pieces_split_sentences_and_shorten_a_long_first_one():
    assert pieces("Volume thirty.") == ["Volume thirty."]
    assert pieces("Done. Anything else?  ") == ["Done.", "Anything else?"]
    long = "I've opened Spotify and snapped it to the left half, so you can see both side by side. Okay?"
    first, second, third = pieces(long)
    assert first.endswith(",") and len(first) < 70 and second.startswith("so you") and third == "Okay?"
    assert pieces("   ") == []
    assert pieces("Okay, I've opened Spotify for you.", longest_first=30, lead=3)[0] == "Okay,"


def test_paced_pieces_never_leave_a_long_piece_waiting_behind_a_short_one():
    from companion.voice.engines import paced
    assert paced(["Done.", "Both windows are side by side now."]) == ["Done. Both windows are side by side now."]
    long_first = ["I've opened Spotify and snapped it to the left.", "Your playlist is on."]
    assert paced(long_first) == long_first
    out = paced(["Ok.", "Sure.", "That's done and dusted for you now.", "Bye."])
    assert out == ["Ok. Sure. That's done and dusted for you now.", "Bye."]
    assert all(len(a) >= 0.8 * len(b) + 10 for a, b in zip(out, out[1:]))


# ---------------------------------------------------------------- accent voices: install state
def test_accent_voices_are_not_installed_until_installed(isolated_app_data):
    assert not catalog.installed("cbx:scottish_female")
    with pytest.raises(OSError, match="Install them in Settings"):
        catalog.download("cbx:scottish_female")
    assert str(accents.home()).startswith(str(isolated_app_data))      # never the real folders


def test_accent_voices_explain_why_they_cant_be_used(isolated_app_data, monkeypatch):
    monkeypatch.setattr(accents, "has_nvidia_gpu", lambda: False)
    ok, why = accents.available()
    assert not ok and "NVIDIA" in why
    with pytest.raises(OSError, match="NVIDIA"):
        accents.install()
    monkeypatch.setattr(accents, "has_nvidia_gpu", lambda: True)
    assert accents.available() == (True, f"One-time install, about {accents.INSTALL_GB} GB.")


def test_install_checks_disk_space_first(isolated_app_data, monkeypatch):
    import shutil
    from collections import namedtuple
    monkeypatch.setattr(accents, "has_nvidia_gpu", lambda: True)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(100e9, 97e9, 3e9))
    ran = []
    monkeypatch.setattr(accents, "_run", lambda *a, **k: ran.append(a))
    with pytest.raises(OSError, match="disk space"):
        accents.install()
    assert ran == []


def test_reference_is_trimmed_joined_and_levelled():
    sr = 16000
    rng = np.random.default_rng(0)

    def clip(seconds, quiet=0.5):
        voice = (rng.standard_normal(int(sr * seconds)) * 0.2).astype(np.float32)
        pad = np.zeros(int(sr * quiet), np.float32)
        return np.concatenate([pad, voice, pad])
    out = accents.build_reference([clip(1.0), clip(5.0), clip(12.0), clip(5.0), clip(5.0)], sr)
    seconds = len(out) / sr
    assert 14 <= seconds <= 17                     # the 1 s and 12 s clips are skipped
    assert abs(np.abs(out).max() - 0.9) < 1e-3
    with pytest.raises(OSError):
        accents.build_reference([clip(4.0)], sr)    # under 6 s of speech isn't enough


# ---------------------------------------------------------------- accent voices: the speech server
FAKE_SERVER = """
import base64, json, sys, time
mode = sys.argv[1]
if mode == "fatal":
    print(json.dumps({"fatal": "RuntimeError: PyTorch can't see an NVIDIA graphics card"}), flush=True)
    sys.exit(1)
print("chatter from a library", flush=True) if mode == "noisy" else None
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if "cancel" in m:
        continue
    if m["text"] == "die.":
        sys.exit(3)
    if m["text"] == "bad.":
        print(json.dumps({"id": m["id"], "error": "ValueError: nope"}), flush=True)
        continue
    audio = (b"\\x00\\x40" * len(m["text"]))          # int16 16384 = 0.5
    print(json.dumps({"id": m["id"], "sr": 24000, "audio": base64.b64encode(audio).decode()}), flush=True)
"""


@pytest.fixture
def fake_sidecar(isolated_app_data, tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(textwrap.dedent(FAKE_SERVER), encoding="utf-8")
    made = []

    def make(mode="ok"):
        side = accents.Sidecar("scottish_female", cmd=[sys.executable, "-I", str(script), mode])
        made.append(side)
        return side
    yield make
    for side in made:
        side.close()


def test_server_answers_in_order_and_at_the_chosen_volume(fake_sidecar):
    eng = accents.AccentEngine("cbx:scottish_female", sidecar=fake_sidecar("noisy"))
    assert eng.wait_ready(10) and eng.ready and not eng.adjustable
    text = "Here is the first long sentence of it. Then a second one. Third."
    out = list(eng.chunks(text, 1.0, 0.5))
    assert [len(c) for c in out] == [len(p) for p in accents.paced(accents.pieces(text))] and len(out) >= 2
    assert all(abs(float(c[0]) - 0.25) < 1e-3 for c in out)


def test_stopping_early_drops_the_rest(fake_sidecar):
    side = fake_sidecar()
    eng = accents.AccentEngine("cbx:scottish_female", sidecar=side)
    eng.wait_ready(10)
    text = "This is quite a long first sentence. A second one. A third one here. And a fourth."
    n = len(accents.paced(accents.pieces(text)))
    assert n >= 2
    gen = eng.chunks(text, 1.0, 1.0)
    next(gen)
    gen.close()                                   # the Speaker was told to stop
    assert side._dropped == n                      # every id from that reply is now unwanted
    assert len(list(eng.chunks("Again.", 1.0, 1.0))) == 1    # and the next reply still works


def test_a_failed_piece_or_a_dead_server_is_an_error_not_a_hang(fake_sidecar):
    eng = accents.AccentEngine("cbx:scottish_female", sidecar=fake_sidecar())
    eng.wait_ready(10)
    with pytest.raises(OSError, match="nope"):
        list(eng.chunks("bad.", 1.0, 1.0))
    with pytest.raises(OSError):
        list(eng.chunks("die.", 1.0, 1.0))
    assert not eng.ready


def test_a_server_that_cannot_start_says_why(fake_sidecar):
    eng = accents.AccentEngine("cbx:scottish_female", sidecar=fake_sidecar("fatal"))
    with pytest.raises(OSError, match="NVIDIA"):
        eng.wait_ready(10)


# ---------------------------------------------------------------- the Speaker's choice of voice
class FakeVoice:
    sample_rate = 24000

    def __init__(self, ready=True):
        self.ready = ready
        self.waited = False

    def wait_ready(self, timeout=0, stop=None):
        self.waited = True
        self.ready = True
        return True


@pytest.fixture
def speaker(isolated_app_data):
    from companion.settings import Settings
    from companion.voice.tts import Speaker
    return Speaker(Settings(), isolated_app_data)


def test_a_warming_voice_hands_replies_to_the_default_voice(speaker, monkeypatch):
    warming, default = FakeVoice(ready=False), FakeVoice()
    monkeypatch.setattr(speaker, "ensure_voice", lambda name=None: warming)
    monkeypatch.setattr(speaker, "fallback_voice", lambda: default)
    assert speaker._voice_for(None, preview=False) is default
    assert speaker._voice_for("cbx:irish_male", preview=True) is warming and warming.waited


def test_a_voice_that_wont_load_falls_back_instead_of_going_silent(speaker, monkeypatch):
    default = FakeVoice()

    def broken(name=None):
        raise OSError("model missing")
    monkeypatch.setattr(speaker, "ensure_voice", broken)
    monkeypatch.setattr(speaker, "fallback_voice", lambda: default)
    speaker.settings.update({"voice.tts_voice": "cbx:irish_male"}, source="settings_ui")
    assert speaker._voice_for(None, preview=False) is default
    speaker.settings.update({"voice.tts_voice": "kokoro:bf_emma"}, source="settings_ui")
    with pytest.raises(OSError):
        speaker._voice_for(None, preview=False)    # the default itself failing is a real error


def test_unloading_closes_the_accent_server(speaker):
    closed = threading.Event()

    class Closable(FakeVoice):
        def close(self):
            closed.set()
    speaker._voice = Closable()
    speaker.unload()
    assert closed.is_set() and not speaker.loaded
