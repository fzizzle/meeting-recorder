from datetime import date

from meeting_recorder.summary import (
    MARKER_PREFIX,
    PROMPT_HEAD,
    build_prompt,
    calendar_line,
    check_dates,
    displayed_summary,
    meeting_date,
    split_transcript,
    summary_target,
)

d = date(2026, 11, 5)


def test_calendar_line_bounds():
    line = calendar_line(d)
    assert line.startswith("The meeting took place on Thursday 05 November 2026.")
    assert "Thu 05 Nov, Fri 06 Nov" in line
    assert line.endswith("Thu 26 Nov.")


def test_build_prompt_order():
    p = build_prompt("HELLO", d)
    i = [p.index(x) for x in (PROMPT_HEAD, calendar_line(d), "TRANSCRIPT:\n", "HELLO")]
    assert i == sorted(i)
    assert "This is part 2 of 3 of the transcript." in build_prompt("HELLO", d, (2, 3))


def test_check_dates_flags_wrong_weekday():
    assert (
        check_dates("- **Fri 14 Nov:** meeting [00:17:25]", d)
        == "- ⚠ **Fri 14 Nov:** meeting [00:17:25] — weekday doesn't match the date: check"
    )


def test_check_dates_keeps_correct():
    for s in ["- Fri 13 Nov x", "Friday, 13 Nov x", "Sat 14 Nov", "Sun 15 Nov"]:
        assert check_dates(s, d) == s


def test_check_dates_year_wrap():
    assert check_dates("Fri 1 Jan", date(2026, 12, 20)) == "Fri 1 Jan"


def test_summary_target_guard(tmp_path):
    assert summary_target(tmp_path) == tmp_path / "summary.md"
    (tmp_path / "summary.md").write_text("# My notes")
    assert summary_target(tmp_path) == tmp_path / "summary.generated.md"
    (tmp_path / "summary.md").write_text(MARKER_PREFIX + " x -->\n")
    assert summary_target(tmp_path) == tmp_path / "summary.md"


def test_displayed_summary_prefers_generated(tmp_path):
    assert displayed_summary(tmp_path) is None
    (tmp_path / "summary.md").write_text("# mine")
    assert displayed_summary(tmp_path) == tmp_path / "summary.md"
    (tmp_path / "summary.generated.md").write_text("gen")
    assert displayed_summary(tmp_path) == tmp_path / "summary.generated.md"
    (tmp_path / "summary.md").write_text(MARKER_PREFIX + " x -->\n")
    assert displayed_summary(tmp_path) == tmp_path / "summary.md"


def test_split_transcript():
    header = "# Title\n\nmeta line\n\n"
    paras = [f"**[00:00:0{i}]** " + " ".join(["w"] * 9) for i in range(3)]
    md = header + "\n\n".join(paras) + "\n"
    count = lambda s: len(s.split())
    parts = split_transcript(md, 25, count)
    assert len(parts) == 2
    assert all(p.startswith(header) for p in parts)
    body = [x for p in parts for x in p[len(header):].strip().split("\n\n")]
    assert body == paras
    assert split_transcript(md, 1000, count) == [md]


def test_meeting_date_from_folder(tmp_path):
    assert meeting_date(tmp_path / "2026-11-05_1800_teams-call") == date(2026, 11, 5)


def test_split_oversized_paragraph():
    header = "# Title\n\nmeta line\n\n"
    para = "**[00:01:00] You:** " + " ".join(f"w{i}." if i % 7 == 6 else f"w{i}" for i in range(58))
    md = header + para + "\n"
    count = lambda s: len(s.split())
    parts = split_transcript(md, 25, count)
    assert len(parts) > 1
    assert all(count(p) <= 25 for p in parts)
    assert all(p.startswith(header + "**[00:01:00] You:**") for p in parts)
    words = [w for p in parts for w in p[len(header):].split() if not w.startswith(("**[", "You:**"))]
    assert words == para.split()[2:]


def test_split_oversized_no_sentences():
    md = "**[00:00:01] Them:** " + " ".join(["x"] * 60)
    parts = split_transcript(md, 10, lambda s: len(s.split()))
    assert all(len(p.split()) <= 10 for p in parts)


def test_split_header_only_and_empty():
    count = lambda s: len(s.split())
    md = "# Title\n\n" + "word " * 50
    assert split_transcript(md, 5, count) == [md]
    assert split_transcript("", 5, count) == [""]


def test_split_counts_each_paragraph_once():
    calls = []

    def count(s):
        calls.append(s)
        return len(s.split())

    paras = [f"**[00:00:0{i}]** " + " ".join(["w"] * 9) for i in range(6)]
    md = "# T\n\n" + "\n\n".join(paras)
    split_transcript(md, 25, count)
    assert len(calls) <= 2 + 6 + 1


def test_check_dates_year_wrap_backwards():
    assert check_dates("Tue 29 Dec", date(2027, 1, 5)) == "Tue 29 Dec"


def test_check_dates_heading():
    out = check_dates("## Fri 14 Nov", d)
    assert out.startswith("## ⚠ Fri 14 Nov")
