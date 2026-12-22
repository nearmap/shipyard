# LED-63: Survive API throttling

The records API now rate-limits (`docs/api.md`), and on most nights the nightly sync dies with HTTP 429 somewhere past page 6,000 of its 20,000 pages, so the export does not run and the store falls a day behind. A full sync takes about 40 minutes. Make the nightly job survive throttling, without missing records and inside its window (`docs/nightly.md`).
