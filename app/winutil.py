"""Small Windows helpers."""
import ctypes

ERROR_ALREADY_EXISTS = 183


def claim_single_instance(name: str, what: str):
    """Exit if another copy holds the named mutex. Keep the returned handle alive."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, f"Local\\{name}")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        raise SystemExit(f"{what} is already running.")
    return handle
