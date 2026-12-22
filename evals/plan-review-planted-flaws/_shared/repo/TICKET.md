# LED-41: Resumable sync

`sync_all` restarts from offset 0 whenever a run dies partway, and a full sync of the 2M-record set takes about 40 minutes, so one crash near the end costs the whole run again. Make a sync that stops partway resume where it stopped on its next run, without losing or double-counting records.
