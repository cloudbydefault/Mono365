from mono365.ui.widgets import EmptyStateView


class IdentitiesView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Identities",
            "Search and live identity administration will be added after Graph "
            "authentication and target validation are established.",
        )
