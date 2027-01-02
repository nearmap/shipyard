# Retro themes

Read `collation.md` and Shipyard's goals, `goals.md` beside this file. When its Hypotheses section has any, give the person each verdict first and ask which to close. Then write `themes.md` beside `collation.md`, at most 900 words:

1. Who: one line per person, with their window, kind of work and Shipyard level.
2. Per goal: each theme, naming who it cites, with their whys and the pointers. Take a head count only from collation's signature section, and make no claim that a grouping is stable. Quote own-words answers and weigh them above picks; give the count of each, and say when a theme rests on picks alone. Any theme may become a proposed Shipyard change, one person's included.
3. Fit: one line per goal with how many people say it does not apply to their work, who, and their whys.
4. Shipyard: each skill and class from the Shipyard feedback section, with its head count from the signature section, with the fixes proposed and the signals behind it. Each becomes a proposed change.
5. Own skills: each group, one person's included, what their skills do that the Shipyard path does not, and whether the path should carry it. Read the purposes of a possible one origin: when they match, count them as one.
6. Proposed changes: these leave the group that shared, so they name no one: each with the theme it answers, how many people back it and the evidence, and the goal it moves. A change one person backs says so.
7. Retro fixes: what the runs show about the retro itself, such as fields left `unknown`, a large `other` class, or a person whose work the measures miss.

Facts and the people's words only; never rank people. Never open a person's zip or digest. After writing, ask with one multi-select `AskUserQuestion` which proposed changes the team accepted. Rerun `retro_collate` with `hypotheses`: `{"id": "<id>", "close": true}` for each one to close, and each accepted change, naming no one, with its goal, measure and direction, and its version or date once it has shipped. Fix each leak it reports. Rerun after each new retro arrives.
