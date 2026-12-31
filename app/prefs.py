"""Your settings for breakthroughs: the "always" people and the AI mode. Set in the window, read by the listener.

The always list holds only the names you choose, never the rest of your contacts.
"""
import json
import sqlite3
from collections.abc import Iterable

SCHEMA = "CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
AI_MODES = ("live", "shadow", "off")  # live: AI can interrupt; shadow: AI only records; off: not asked
DEFAULT_AI_MODE = "live"
FOCUS_VIEWS = ("counts", "names", "everything")  # what Held and History show during a session
DEFAULT_FOCUS_VIEW = "names"


class PrefStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.executescript(SCHEMA)

    def _get(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM prefs WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO prefs (key, value) VALUES (?, ?) "
                            "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    def _names(self, key: str) -> tuple[str, ...]:
        raw = self._get(key)
        try:
            names = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            return ()
        return tuple(n for n in names if isinstance(n, str)) if isinstance(names, list) else ()

    def _set_names(self, key: str, names: Iterable[str]) -> None:
        """Trimmed, blanks and repeats (any case) dropped, sorted."""
        unique: dict[str, str] = {}
        for name in names:
            cleaned = " ".join(name.split())
            if cleaned:
                unique.setdefault(cleaned.casefold(), cleaned)
        self._set(key, json.dumps(sorted(unique.values(), key=str.casefold)))

    def own_number(self) -> str | None:
        """Your own number: where group replies are texted for your iPhone Shortcut to forward."""
        return self._get("own_number") or None

    def set_own_number(self, raw: str) -> None:
        """'' clears it; anything else must be a phone number."""
        from mapmsg import normalize_number
        self._set("own_number", normalize_number(raw) if raw.strip() else "")

    def group_token(self) -> str:
        """The secret in group-reply triggers, made once; your Shortcut only reacts to it."""
        token = self._get("group_token")
        if not token:
            from group_chat import new_token
            token = new_token()
            self._set("group_token", token)
        return token

    def always(self) -> tuple[str, ...]:
        return self._names("always")

    def set_always(self, names: Iterable[str]) -> None:
        self._set_names("always", names)

    def add_always(self, name: str) -> None:
        self.set_always((*self.always(), name))

    def always_declined(self) -> tuple[str, ...]:
        """People you said no to adding to the always list: never suggested again."""
        return self._names("always_declined")

    def decline_always(self, name: str) -> None:
        self._set_names("always_declined", (*self.always_declined(), name))

    def ai_mode(self) -> str:
        mode = self._get("ai_mode")
        return mode if mode in AI_MODES else DEFAULT_AI_MODE

    def set_ai_mode(self, mode: str) -> None:
        if mode not in AI_MODES:
            raise ValueError(f"unknown AI mode: {mode!r}")
        self._set("ai_mode", mode)

    def focus_view(self) -> str:
        view = self._get("focus_view")
        return view if view in FOCUS_VIEWS else DEFAULT_FOCUS_VIEW

    def set_focus_view(self, view: str) -> None:
        if view not in FOCUS_VIEWS:
            raise ValueError(f"unknown focus view: {view!r}")
        self._set("focus_view", view)
