from prop_budget import QUICK_FLOOR, examples


def test_deep_runs_every_case(monkeypatch):
    monkeypatch.setenv("FOCUSAGENT_DEEP", "1")
    assert [examples(n) for n in (30, 300, 3000)] == [30, 300, 3000]


def test_quick_runs_a_tenth_but_never_below_the_floor(monkeypatch):
    monkeypatch.delenv("FOCUSAGENT_DEEP", raising=False)
    assert examples(3000) == 300
    assert examples(300) == QUICK_FLOOR
    assert examples(20) == 20  # a count already below the floor is kept


def test_only_the_value_1_turns_deep_on(monkeypatch):
    for value in ("0", "", "yes"):
        monkeypatch.setenv("FOCUSAGENT_DEEP", value)
        assert examples(3000) == 300


def test_the_switch_is_read_on_every_call(monkeypatch):
    # A value cached when the module was first imported would let one test's setting leak
    # into every later test in the run, so the full check could quietly run quick counts.
    monkeypatch.delenv("FOCUSAGENT_DEEP", raising=False)
    assert examples(3000) == 300
    monkeypatch.setenv("FOCUSAGENT_DEEP", "1")
    assert examples(3000) == 3000
