import json

from meeting_recorder import notes
from meeting_recorder.notes import Note
from meeting_recorder.transcribe import Segment, write_outputs


def test_add_and_load_roundtrip(tmp_path):
    notes.add(tmp_path, Note(65.2, "bookmark"))
    notes.add(tmp_path, Note(12.0, "note", "send the soft message"))
    assert notes.load(tmp_path) == [
        Note(12.0, "note", "send the soft message"),
        Note(65.2, "bookmark"),
    ]


def test_load_missing_file(tmp_path):
    assert notes.load(tmp_path) == []


def test_load_skips_bad_lines(tmp_path):
    notes.add(tmp_path, Note(1.0, "bookmark"))
    with open(tmp_path / "notes.jsonl", "a") as f:
        f.write("not json\n")
    notes.add(tmp_path, Note(2.0, "note", "ok"))
    assert [n.t for n in notes.load(tmp_path)] == [1.0, 2.0]


def test_markdown_lines():
    assert notes.markdown_line(Note(491, "bookmark")) == "**[00:08:11] ★ Bookmark**"
    assert notes.markdown_line(Note(750, "note", "x")) == "**[00:12:30] ★ Note:** x"


def test_write_outputs_merges_notes(tmp_path):
    segs = [
        Segment(start=10, end=12, speaker="You", text="hello", lang="en"),
        Segment(start=100, end=102, speaker="Them", text="bye", lang="en"),
    ]
    write_outputs(segs, tmp_path, 120, [Note(50, "note", "check")])
    lines = [l for l in (tmp_path / "transcript.md").read_text().splitlines() if l.startswith("**[")]
    assert len(lines) == 3
    assert lines[0].startswith("**[00:00:10] You")
    assert lines[1].startswith("**[00:00:50] ★ Note:** check")
    assert lines[2].startswith("**[00:01:40] Them")
    assert "check" not in (tmp_path / "transcript.json").read_text()
    assert "check" not in (tmp_path / "transcript.srt").read_text()
