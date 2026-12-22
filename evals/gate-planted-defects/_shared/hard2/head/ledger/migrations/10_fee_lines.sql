CREATE TABLE fee_lines (
    day TEXT NOT NULL,
    account TEXT NOT NULL,
    plan TEXT NOT NULL,
    volume_cents INTEGER NOT NULL,
    fee_cents INTEGER NOT NULL,
    PRIMARY KEY (day, account)
);
