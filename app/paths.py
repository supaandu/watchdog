"""Where Watchdog keeps its data. Shared by the listener and the window."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Watchdog"
DATABASE = DATA_DIR / "watchdog.db"
