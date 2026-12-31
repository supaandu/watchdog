from senders import SenderDirectory, map_time

ENTRIES = [
    ("+15551234567", "+1 555 123 4567", "20261223T224000"),
    ("+15559990000", "+15559990000", "20261223T223000"),
    ("jo@example.com", "jo@example.com", "20261223T223500"),
    ("+15550001111", "+15550001111", "20261223T225000"),
    ("+15550002222", "+15550002222", "20261223T225000"),  # same second, different person
    ("bob", "+15558887777", "20261223T226000"),
    ("al@icloud.com", "al@icloud.com", "20261223T226001"),  # email one second later
]
DIRECTORY = SenderDirectory().merged(ENTRIES)


def test_map_time_becomes_iso_seconds():
    assert map_time("20261223T224000") == "2026-12-23T22:40:00"
    assert map_time("20261223T224000-0500") == "2026-12-23T22:40:00"
    assert map_time("garbage") is None


def test_address_comes_from_the_message_with_the_same_time():
    assert DIRECTORY.address_for("2026-12-23T22:40:00") == "+15551234567"


def test_one_second_of_drift_still_matches_when_nothing_is_exact():
    assert DIRECTORY.address_for("2026-12-23T22:40:01") == "+15551234567"


def test_exact_second_wins_over_a_neighbour():
    directory = SenderDirectory().merged([("a", "+15551110000", "20261223T220000"),
                                          ("b", "+15552220000", "20261223T220001")])
    assert directory.address_for("2026-12-23T22:00:01") == "+15552220000"


def test_ambiguous_seconds_email_sources_and_misses_give_none():
    assert DIRECTORY.address_for("2026-12-23T22:50:00") is None
    assert DIRECTORY.address_for("2026-12-23T22:35:00") is None
    assert DIRECTORY.address_for("2026-12-23T22:45:00") is None


def test_an_email_next_to_a_phone_message_makes_the_drift_match_ambiguous():
    assert DIRECTORY.address_for("2026-12-23T23:00:00") is None  # not listed at all
    directory = SenderDirectory().merged([("bob", "+15558887777", "20261223T230000"),
                                          ("al", "al@icloud.com", "20261223T230001")])
    assert directory.address_for("2026-12-23T23:00:01") is None  # Al's own (email) message


def test_unreadable_times_give_none():
    assert DIRECTORY.address_for("") is None and DIRECTORY.address_for("not a time") is None


def test_merging_keeps_older_matches_and_returns_a_new_directory():
    newer = DIRECTORY.merged([("x", "+15553334444", "20261223T230000")])
    assert newer.address_for("2026-12-23T22:40:00") == "+15551234567"
    assert newer.address_for("2026-12-23T23:00:00") == "+15553334444"
    assert DIRECTORY.address_for("2026-12-23T23:00:00") is None
