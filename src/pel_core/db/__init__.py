"""PostgreSQL access. One login role and engine per purpose, no shared credentials (ADR-0006):
``app``, ``query``, ``migrator`` and ``console``."""
