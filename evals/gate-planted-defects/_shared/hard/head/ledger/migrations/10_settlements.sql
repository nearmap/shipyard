CREATE TABLE settlements (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT NOT NULL UNIQUE,
    account TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    balance_after_cents INTEGER NOT NULL,
    settled_at INTEGER NOT NULL
);
CREATE INDEX settlements_account ON settlements (account, seq);
