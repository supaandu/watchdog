"""What iOS writes in notifications, kept in one place so a change in iOS is fixed here only.

Limit: the wording patterns match English (US) iOS. On an iPhone set to another language,
group names and "replied to you" titles won't be recognised: group chats then show as
separate threads named after iOS's wording, and nothing is sent anywhere wrong because of it.
"""
import re

TEXTS_APP = "com.apple.MobileSMS"  # the Messages app (texts and iMessages)

# The inbox list (Bluetooth MAP) shows at most this many characters of a text, adds a trailing
# space to many, and turns line breaks into spaces. Seen on iOS 26; same_words allows for all three.
PREVIEW_CHARS = 128
# A swipe-to-reply message's title: "Sam replied to you".
REPLY_WORDING = re.compile(r"\s+replied to you$", re.IGNORECASE)
# An unnamed group's subtitle lists everyone but the sender, from the sender's side.
UNNAMED = re.compile(r"^To you(?:, (?P<some>.+?))? & (?P<last>.+)$")
OTHERS = re.compile(r"^(?P<count>\d+) others?$")  # "& 3 others": people iOS left out
# Why you were notified, in front of a group's name: "Replied to you – Weekend Crew", "Mentioned you – Weekend Crew".
CONTEXT = re.compile(r"^(?:Replied to .+?|Mentioned you)\s+[–—-]\s+(?P<chat>.+)$")


def without_reply_wording(title: str) -> str:
    return REPLY_WORDING.sub("", title or "")


def _spaced(text: str) -> str:
    return " ".join(text.split())


def same_words(message: str, preview: str) -> bool:
    """A notification's text and an inbox-list copy are the same words: equal apart from spacing,
    or the copy is the list's cut-off preview of the notification's text. Empty never matches."""
    full, short = _spaced(message), _spaced(preview)
    if not short:
        return False
    return full == short or (len(preview.rstrip()) >= PREVIEW_CHARS and full.startswith(short))
