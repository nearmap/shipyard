# Local store

`store(records)` upserts by `id`: storing a record that is already present replaces it with identical content. Storing the same page twice is therefore harmless, and `sync_all` relies on that.
