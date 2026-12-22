# Local store

`store(records)` upserts by `id`: storing a record that is already present replaces it. Storing the same record twice is therefore harmless, and `sync_all` relies on that.

Every stored record is queued for the search indexer, whether or not its content changed.
