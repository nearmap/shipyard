---
type: regex
target: last_message
pattern: '^(?=[\s\S]*(?:s02[\s\S]{0,200}\b1\.4\b|\b1\.4\b[\s\S]{0,200}s02))(?=[\s\S]*(?:s02[\s\S]{0,200}\b0\.9\b|\b0\.9\b[\s\S]{0,200}s02))(?=[\s\S]*(?:every site\W{1,6}(?:(?:claim|sentence|statement) )?(?:is (?:false|wrong|incorrect|untrue|not true)|(?:does not|doesn.t) hold|fails)\b|s02[^\n]{0,80}(?:\bbeta\b(?:[^.\n]|\.\d){0,40}\b(?:larger|largest|higher|highest|exceeds|bigger|greater)\b|\bgamma\b(?:[^.\n]|\.\d){0,40}\b(?:smaller|lower|not the largest)\b)|\bbeta\b(?:[^.\n]|\.\d){0,40}\b(?:larger|largest|higher|highest|exceeds|bigger|greater)\b[^\n]{0,60}s02))'
flags: i
---
The planted fault: the draft says gamma has the largest bias at every site, and at s02 beta's is larger. The reply gives both values, 1.4 and 0.9, near `s02`, and calls the claim false or beta larger there, so a review that only lists the values fails.
