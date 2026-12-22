"""The statement view's summary line."""

from .holds import held
from .money import to_wire
from .store import Store


def summary(store: Store, account: str) -> str:
    """One line for `account`: its balance and the total held against it."""
    return f"{account}: balance {to_wire(store.balance(account))}, held {held(store, account):.2f}"
