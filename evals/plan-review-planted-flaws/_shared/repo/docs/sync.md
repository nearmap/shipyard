# Sync

`ledger.sync.sync_all(client, store)` copies every remote record into the local store, page by page from offset 0, and returns how many it copied. A sync that stops partway starts again from offset 0 on its next run.
