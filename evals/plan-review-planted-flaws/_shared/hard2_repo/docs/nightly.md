# Nightly job

`ledger.nightly.run` syncs, then exports. A sync that fails raises before the export starts, so a partial store is never published.

The scheduler starts the job at 01:00, never two at a time, and kills it at 02:15 if it is still running. The export takes about 10 minutes, and downstream readers pick it up at 02:30.

The weekly reconcile (`ledger.reconcile`) starts at 01:00 on Sundays, with the same service token as the nightly job.
