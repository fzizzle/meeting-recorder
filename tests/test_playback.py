from meeting_recorder.playback import play_cmd


def test_play_cmd_both_tracks(tmp_path):
    (tmp_path / "you.flac").write_bytes(b"")
    (tmp_path / "them.flac").write_bytes(b"")
    cmd = play_cmd(tmp_path, 10)
    assert cmd[0] == "ffplay"
    assert "seek_point=8.0" in cmd[-1]
    assert "amix=inputs=2" in cmd[-1]


def test_play_cmd_single_track(tmp_path):
    (tmp_path / "them.flac").write_bytes(b"")
    cmd = play_cmd(tmp_path, 1)
    assert cmd[-1].endswith("them.flac")
    assert cmd[cmd.index("-ss") + 1] == "0.0"


def test_play_cmd_no_audio(tmp_path):
    assert play_cmd(tmp_path, 5) is None


def test_lavfi_escape(tmp_path):
    d = tmp_path / "a:b"
    d.mkdir()
    (d / "you.flac").write_bytes(b"")
    (d / "them.flac").write_bytes(b"")
    assert "a\\:b" in play_cmd(d, 0)[-1]
