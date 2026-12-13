"""Competitions and their entries: the medal test now, competitions and intervarsity later (the same tables, migration 021).

  rules.py      the rules hook: what may be paired (allows everything for now, warns) and who is tested by default
  matching.py   finds who a named partner probably is: identifiers first, then names
  queries.py    reading: the competition, entries, partnerships and their status, and the events with who is in them
  commands.py   what the coordinator (and later the entrants) can do; each one writes ordinary rows and an audit action (app/audit.py)
  views.py      the coordinator's screen (admin only); cli.py the commands for local testing and seeding
"""
