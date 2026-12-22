# LED-58: Store only what changed

The nightly `sync_all` stores all 2M records again, although about 3,000 are created, amended or retired on a typical day. Every store write is re-indexed downstream (`docs/store.md`), so the indexer spends most of each night on records that did not change. Make the nightly sync store only the records that are new or changed since the previous sync, without missing a change.
