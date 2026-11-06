from meeting_recorder import route


def test_bare_meet_on_a_terminal_opens_the_tui():
    assert route([], True) == ["tui"]


def test_name_on_a_terminal_goes_to_the_tui():
    assert route(["client sync"], True) == ["tui", "client sync"]


def test_flags_without_a_terminal_record():
    assert route(["--mic", "x"], False) == ["record", "--mic", "x"]


def test_bare_meet_without_a_terminal_records():
    assert route([], False) == ["record"]


def test_explicit_record_is_kept():
    assert route(["record", "x"], True) == ["record", "x"]


def test_library_is_a_command():
    assert route(["library"], True) == ["library"]


def test_detach_on_a_terminal_records_in_the_background():
    assert route(["-d", "client sync"], True) == ["record", "-d", "client sync"]
    assert route(["client sync", "--detach"], True) == ["record", "client sync", "--detach"]


def test_detach_without_a_name_records_in_the_background():
    assert route(["-d"], True) == ["record", "-d"]
    assert route(["--detach"], True) == ["record", "--detach"]
    assert route(["-d"], False) == ["record", "-d"]


def test_detach_after_an_explicit_command_is_kept():
    assert route(["tui", "-d"], True) == ["tui", "-d"]
