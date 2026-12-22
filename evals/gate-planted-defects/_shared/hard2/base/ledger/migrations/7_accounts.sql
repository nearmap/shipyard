-- Migrations 1 to 6 were squashed into this one.
CREATE TABLE accounts (
    account TEXT PRIMARY KEY,
    balance_cents INTEGER NOT NULL
);
CREATE TABLE checkpoints (
    job TEXT PRIMARY KEY,
    done_until INTEGER NOT NULL
);
