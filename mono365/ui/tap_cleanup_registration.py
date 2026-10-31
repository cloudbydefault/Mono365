"""UI signals when Teams TAP cleanup records are registered (Checkpoint C.2)."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal


class TapCleanupRegistrationNotifier(QObject):
    """Notifies the cleanup scheduler that a new record was persisted."""

    schedule_registered = pyqtSignal()

    def notify_schedule_registered(self) -> None:
        self.schedule_registered.emit()
