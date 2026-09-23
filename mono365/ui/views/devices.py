from mono365.ui.widgets import EmptyStateView


class DevicesView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Devices",
            "Device snapshots will support context and target discovery; live "
            "Graph state will remain authoritative for future actions.",
        )
