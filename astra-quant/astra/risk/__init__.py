"""Risk Engine: an independent module with priority over every AI agent.

- ``engine``      pure, deterministic rules and position sizing
- ``portfolio``   current paper-portfolio state from the database
- ``kill_switch`` persistent kill switch
- ``service``     evaluates proposals, persists decisions and risk events
- ``guard``       database-level hook: no opening order without an approval
"""
