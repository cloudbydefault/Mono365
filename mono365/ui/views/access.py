from mono365.ui.widgets import EmptyStateView


class AccessView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Access",
            "Access administration will require explicit permissions, live "
            "validation, preview, and verification.",
        )
