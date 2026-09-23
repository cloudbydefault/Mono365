from mono365.ui.widgets import EmptyStateView


class SettingsView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Settings",
            "Tenant, report source, and safety preferences will be configured here.",
        )
