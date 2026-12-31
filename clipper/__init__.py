"""RoundReel: automatic Counter-Strike 2 highlight clipper + poster."""

__version__ = "0.4.4"

# Public app identity shown by Windows (window title, taskbar, notifications, shortcut).
# Keep APP_USER_MODEL_ID stable: the desktop shortcut carries the same id so the taskbar
# groups the window under the app's own icon/name instead of the pythonw.exe launcher.
APP_NAME = "RoundReel"
APP_USER_MODEL_ID = "RoundReel.Desktop"
