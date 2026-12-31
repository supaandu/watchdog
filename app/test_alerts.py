from alerts import MESSAGES, toast_xml


def test_text_is_escaped_for_xml():
    assert "&lt;b&gt; &amp; co" in toast_xml("<b> & co", "x")


def test_every_alert_kind_has_a_title_and_body():
    assert all(title and body for title, body in MESSAGES.values())
