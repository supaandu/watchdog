"""Windows notifications from Watchdog itself (link lost / restored)."""
import logging
import winreg
from xml.sax.saxutils import escape

from winrt.windows.data.xml.dom import XmlDocument
from winrt.windows.ui.notifications import ToastNotification, ToastNotificationManager

APP_ID = "Watchdog"
APP_KEY = rf"Software\Classes\AppUserModelId\{APP_ID}"
MESSAGES = {
    "lost": ("Phone link lost",
             "Notifications from your iPhone are not reaching this PC. Check your phone directly."),
    "restored": ("Phone link back", "Your iPhone's notifications are reaching this PC again."),
    "no-iphone": ("No iPhone found",
                  "Pair your iPhone over Bluetooth and turn on Share System Notifications."),
    "error": ("Watchdog hit an error",
              "It is restarting. Until it says the link is back, check your phone directly."),
}

log = logging.getLogger("watchdog.alerts")


def register() -> None:
    """Windows shows toasts from unpackaged apps only under a registered app ID."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APP_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_ID)


def unregister() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, APP_KEY)
    except FileNotFoundError:
        pass


def toast_xml(title: str, body: str) -> str:
    return ('<toast><visual><binding template="ToastGeneric">'
            f"<text>{escape(title)}</text><text>{escape(body)}</text>"
            "</binding></visual></toast>")


def show(kind: str) -> None:
    title, body = MESSAGES[kind]
    try:
        document = XmlDocument()
        document.load_xml(toast_xml(title, body))
        ToastNotificationManager.create_toast_notifier(APP_ID).show(ToastNotification(document))
    except OSError as error:  # never let a failed alert stop the listener
        log.error("could not show %r alert: %s", kind, error)
