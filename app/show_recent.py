"""Print the most recent stored notifications, text included, to this console only.

    python show_recent.py        last 20
    python show_recent.py 50     last 50
"""
import argparse
import sys

from paths import DATABASE
from store import Store


def printable(text: str) -> str:
    """Drop control characters, so a message cannot send escape codes to the terminal."""
    return "".join(ch if ch.isprintable() else " " for ch in text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("count", nargs="?", type=int, default=20)
    count = parser.parse_args().count
    if not DATABASE.exists():
        raise SystemExit(f"No data yet at {DATABASE}. Start service.py first.")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    with Store(str(DATABASE)) as store:
        for stored in reversed(store.recent(count)):
            item = stored.notification
            state = f"read on phone {stored.removed_at[11:16]}" if stored.removed_at else "unread"
            text = " | ".join(part for part in (item.subtitle, item.message) if part)
            line = f"{item.received_at[5:16].replace('T', ' ')}  {item.app:<28} {item.title}: {text}  [{state}]"
            print(printable(line))


if __name__ == "__main__":
    main()
