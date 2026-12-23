# Stall watch

A background command that hangs sends no notification. One you expect to run over ten minutes writes its own pid (`echo $$ > <pid-file>`) and a progress file, and gets this beside it, as its own `run_in_background` command:

`${CLAUDE_PLUGIN_ROOT}/scripts/stall_watch.sh <progress-file> <stall-seconds> "$(cat <pid-file>)"`

Set `<stall-seconds>` to three times the slowest unit in a pilot or earlier run; without one, to at least 600. Exit 3 means stalled and wakes the session: find the slow unit before you wait longer. It never stops the job. A dispatched agent gets none.
