"""The permission subsystem: the gate, and the record of what it decided.

The gate is the only path to a side effect, and the audit log is the
complete record of every decision it makes. Neither of them runs a tool:
that is the executor's job (ARCHITECTURE.md §3.17).
"""

from .audit import AuditEntry, AuditLog
from .gate import (
    DEFAULT_PROMPT_TIMEOUT_SECONDS,
    ApprovalPrompt,
    PermissionGate,
)

__all__ = [
    "DEFAULT_PROMPT_TIMEOUT_SECONDS",
    "ApprovalPrompt",
    "AuditEntry",
    "AuditLog",
    "PermissionGate",
]
