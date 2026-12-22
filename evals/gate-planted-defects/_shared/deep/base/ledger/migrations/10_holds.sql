CREATE TABLE holds (
    ref TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
);
-- The reporting process reads this view too.
CREATE VIEW account_holds AS
SELECT account, SUM(amount_cents) / 100.0 AS held FROM holds GROUP BY account;
