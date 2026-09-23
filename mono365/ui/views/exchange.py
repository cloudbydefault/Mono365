from mono365.ui.widgets import EmptyStateView


class ExchangeView(EmptyStateView):
    def __init__(self) -> None:
        super().__init__(
            "Exchange",
            "Exchange Online operations will use a dedicated workload adapter "
            "where Graph REST is not sufficient.",
        )
