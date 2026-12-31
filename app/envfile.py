"""Optional app/.env file for secrets such as ANTHROPIC_API_KEY.

A key already set in Windows wins over the file. Git ignores .env; .env.example shows the shape.
"""
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).with_name(".env")


def load(path: Path = ENV_FILE) -> bool:
    """Read the file into the environment without overriding what is set. True if the file exists."""
    if not path.is_file():
        return False
    load_dotenv(path, override=False, encoding="utf-8-sig")  # utf-8-sig: Notepad may add a BOM
    return True
