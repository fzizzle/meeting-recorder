from meeting_recorder.library import Hit, parse_ts, scan, search


def test_parse_ts():
    assert parse_ts("• x [00:12:59]") == 779.0
    assert parse_ts("none") is None


def test_scan_statuses(meetings_root):
    live = [{"dir": str(meetings_root / "2026-11-06_1200_live"), "phase": "recording"}]
    ms = scan(meetings_root, live)
    assert [m.status for m in ms] == ["● REC", "✓ summary", "transcript only", "audio only"]
    assert ms[0].duration == "?"
    assert ms[1].duration == "00:20:48"
    assert ms[1].name == "teams-call"
    assert ms[3].name == ""
    assert ms[1].when.year == 2026


def test_scan_status_audio_only_single_track(tmp_path):
    d = tmp_path / "2026-11-05_1000"
    d.mkdir()
    (d / "them.flac").write_bytes(b"")
    assert scan(tmp_path, [])[0].status == "audio only"


def test_scan_ignores_other_dirs(tmp_path):
    (tmp_path / "random").mkdir()
    (tmp_path / "random" / "notes.txt").write_text("x")
    assert scan(tmp_path, []) == []


def test_scan_live_phases(meetings_root):
    d = meetings_root / "2026-11-04_0900_standup"
    for phase in ("queued", "transcribing", "summarizing"):
        ms = scan(meetings_root, [{"dir": str(d), "phase": phase}])
        assert [m for m in ms if m.path == d][0].status == phase


def test_search_casefold_accents(tmp_path):
    d = tmp_path / "2026-11-05_1000"
    d.mkdir()
    (d / "transcript.md").write_text(
        "Duration: 00:01:00\n\n**[00:06:04] You:** Je ne me souviens pas, mais je peux vérifier\n"
    )
    hits = search(tmp_path, "VÉRIFIER")
    assert len(hits) == 1 and isinstance(hits[0], Hit)
    assert hits[0].ts == "00:06:04"
    assert search(tmp_path, "") == []


def test_search_newest_first_and_limit(meetings_root):
    for n in ("2026-11-05_1800_teams-call", "2026-11-04_0900_standup"):
        p = meetings_root / n / "transcript.md"
        p.write_text(p.read_text() + "**[00:00:09] You:** needle\n")
    hits = search(meetings_root, "needle")
    assert [h.path.name for h in hits] == ["2026-11-05_1800_teams-call", "2026-11-04_0900_standup"]
    assert len(search(meetings_root, "needle", limit=1)) == 1


def test_search_ignores_speaker_label(tmp_path):
    d = tmp_path / "2026-11-05_1000"
    d.mkdir()
    (d / "transcript.md").write_text(
        "**[00:00:01] You:** hello there\n**[00:00:02] Them:** and you too\n")
    hits = search(tmp_path, "you")
    assert [h.ts for h in hits] == ["00:00:02"]
    assert hits[0].line.startswith("**[00:00:02] Them:**")


def test_scan_shows_a_stopping_meeting_as_stopping(meetings_root):
    from meeting_recorder import library

    live = [{"dir": str(meetings_root / "2026-11-06_1200_live"), "phase": "stopping"}]
    [m] = [m for m in library.scan(meetings_root, live) if m.name == "live"]
    assert m.status == "stopping"
