from mono365.ui.widgets import EmptyStateView


class GroupsView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Groups",
            "Group discovery and administration are not implemented in v0.1.",
        )
