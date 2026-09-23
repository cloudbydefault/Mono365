from mono365.ui.widgets import EmptyStateView


class ActionCenterView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Action Center",
            "Future previews and explicitly approved operations will be staged "
            "here. No actions are available in this development build.",
        )
