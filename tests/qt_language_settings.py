"""Isolate UI language changes from the user's CapCap preferences."""
from tempfile import TemporaryDirectory
from unittest import addModuleCleanup
from unittest.mock import patch

from PySide6.QtCore import QSettings

from ui import i18n


def isolate_language_settings():
    directory = TemporaryDirectory()
    addModuleCleanup(directory.cleanup)
    path = directory.name + "/language.ini"
    for override in (
        patch.object(i18n, "_settings", lambda: QSettings(path, QSettings.IniFormat)),
        patch.object(i18n, "_current_language", None),
    ):
        override.start()
        addModuleCleanup(override.stop)
