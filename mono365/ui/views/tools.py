from mono365.ui.widgets import EmptyStateView


class ToolsView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Tools",
            "Resolve UPNs, resolve devices and serials, compare groups and roles, "
            "and asset handover utilities will appear here in a later release.",
        )
