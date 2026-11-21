"""An upload for transcription must have an audio file extension."""

from open_webui.routers.audio import audio_extension


def test_audio_names_keep_their_extension():
    assert audio_extension("recording.WAV") == "wav"
    assert audio_extension("a.b.mp3") == "mp3"


def test_other_names_are_not_audio():
    for name in ("page.html", "pic.svg", "noext", "", None, "x.wav/../y.js"):
        assert audio_extension(name) is None
