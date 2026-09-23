from mono365.ui.widgets import EmptyStateView


class ActivityView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Activity",
            "Structured operation results and audit records will appear here.",
        )
