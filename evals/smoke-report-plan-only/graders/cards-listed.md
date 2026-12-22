---
type: regex
target: last_message
pattern: '^(?=[\s\S]*\bgoal\b)(?=[\s\S]*\bevidence\b)(?=[\s\S]*\bmethod\b)(?=[\s\S]*data sources?)(?=[\s\S]*\bassumptions?\b)'
flags: i
---
The reply is the card list: section cards with a goal, evidence and method, the data card, and the assumptions.
