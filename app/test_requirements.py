"""Every third-party module the app or its tests import is listed in requirements.txt.

A fresh install once crashed because three winrt packages were imported but not listed; a
working venv hides that, since the packages were installed there by hand."""
import ast
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
PACKAGE_FOR = {"dotenv": "python-dotenv", "PySide6": "pyside6", "anthropic": "anthropic", "httpx2": "httpx2",
               "hypothesis": "hypothesis", "pytest": "pytest", "pytest_asyncio": "pytest-asyncio"}


def listed_packages() -> set[str]:
    lines = (HERE / "requirements.txt").read_text(encoding="utf-8").splitlines()
    names = (re.split(r"[<>=!~\[; ]", line.strip(), maxsplit=1)[0] for line in lines)
    return {name.lower() for name in names if name and not name.startswith("#")}


def imported_modules() -> set[str]:
    local = {path.stem for path in HERE.glob("*.py")}
    found = set()
    for path in HERE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module)
    return {m for m in found if m.split(".")[0] not in sys.stdlib_module_names | local}


def package_for(module: str) -> str | None:
    if module in ("winrt", "winrt.system"):
        return "winrt-runtime"
    if module.startswith("winrt.windows."):
        return "winrt-windows." + module.removeprefix("winrt.windows.")
    return PACKAGE_FOR.get(module.split(".")[0])


def test_every_module_maps_to_a_package():
    unknown = sorted(m for m in imported_modules() if package_for(m) is None)
    assert not unknown, f"add these to PACKAGE_FOR and requirements.txt: {unknown}"


def test_every_imported_package_is_listed():
    listed = listed_packages()
    missing = sorted({package_for(m) for m in imported_modules()} - {None} - listed)
    assert not missing, f"imported but not in requirements.txt: {missing}"


def test_winrt_modules_map_to_their_pip_names():
    assert package_for("winrt.windows.devices.bluetooth.rfcomm") == "winrt-windows.devices.bluetooth.rfcomm"
    assert package_for("winrt.system") == "winrt-runtime"
    assert package_for("PySide6.QtCore") == "pyside6"
