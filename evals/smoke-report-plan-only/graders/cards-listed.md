---
type: regex
target: last_message
pattern: '^(?=(?:[\s\S]*?\bgoal\b){2})(?=[\s\S]*\bevidence\b)(?=[\s\S]*\bmethod\b)(?=[\s\S]*gamma\.jsonl)(?=[\s\S]*reference\.json)(?=[\s\S]*\bassumptions?\b)'
flags: i
---
The reply is the card list: at least two section cards with a goal, their evidence and method, the data card naming `gamma.jsonl` and `reference.json`, and the assumptions. A refusal that only names the parts of a card fails.
