"""Errors the ledger raises on purpose."""


class LedgerError(Exception):
    """Base class of every ledger error."""


class UnknownAccount(LedgerError):
    """The account has no row in the store."""


class TransientError(LedgerError):
    """The operation can succeed if it is repeated later."""


class StoreBusy(TransientError):
    """Another process holds the database lock."""


class UpstreamUnavailable(TransientError):
    """The records API could not be reached."""
