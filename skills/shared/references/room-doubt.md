# When a room is in doubt, for planning and building

Planning and building never write to the room.

- An answer is in doubt when it is printed as anything but agreed, when it is marked look again, or when it is not there. Nothing else is a doubt: code works out both.
- When the room cannot be read (no tool, no access, a read that is not whole), every answer is in doubt.
- `--builds <id> ...` says for each id of a build's finding which facts have it, or `not in the room`.

## Is a plan out of date

An execution plan's `Room:` line ends with `read at rev <N>`, the `checked_to` of the read it was written from. Run `room records <read> <the references of that line> --since <N>`. The plan is out of date unless `changed` says `nothing`, and when its line has no such number.
