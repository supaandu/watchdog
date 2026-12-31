from ios_text import PREVIEW_CHARS, same_words


def test_identical_words_match():
    assert same_words("I’m so tired", "I’m so tired")


def test_spacing_the_inbox_list_changes_still_matches():
    assert same_words("I’m so bored", "I’m so bored ")  # the list adds a trailing space
    assert same_words("line one\nline two", "line one line two")  # and turns line breaks into spaces
    assert same_words("a\r\n\r\nb", "a  b")


def test_a_preview_cut_at_the_lists_limit_matches_the_full_text():
    full = "word " * 40
    assert same_words(full, full[:PREVIEW_CHARS])


def test_a_short_prefix_is_a_different_text():
    assert not same_words("ok see you there", "ok")
    assert not same_words("ok", "ok see you there")


def test_other_differences_never_match():
    assert not same_words("Ok", "ok")
    assert not same_words("I’m so tired", "I'm so tired")  # curly vs straight quote: not the same characters
    assert not same_words("Adrian Sorel loved “hi”", "Adrian loved “hi”")


def test_empty_never_matches():
    assert not same_words("", "")
    assert not same_words("   ", " ")


def test_a_complete_text_one_short_of_the_limit_plus_the_lists_space_is_not_a_cut():
    whole = "a" * (PREVIEW_CHARS - 1)
    assert not same_words(whole + " and more", whole + " ")
