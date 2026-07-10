"""Specialized microstructure replay backends.

These backends are intentionally outside the standard strategy runtime. They
may use framework-specific event loops but must return normalized reports at
the application boundary.
"""
