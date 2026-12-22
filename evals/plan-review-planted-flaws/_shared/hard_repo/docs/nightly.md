# Nightly job

`ledger.nightly.run` syncs, checks the sync against the high-water file, then exports. A sync that comes up short raises before the export starts, so a partial store is never published.

The weekly audit (`ledger.audit`) is a separate job; the two share only `ledger.state`.
