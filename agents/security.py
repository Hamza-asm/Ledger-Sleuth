"""
agents/security.py
==================
Ledger Sleuth — Security Utilities

Provides input sanitization and security helpers used across all agents.

Security layers implemented here:
  1. Prompt injection defense — strips injection-style instructions from user input
  2. PII pseudonymization — masks staff/customer identifiers before LLM context
  3. Log redaction — ensures raw row data is never written to persistent logs
"""

import re
import logging
from typing import Any

logger = logging.getLogger("ledger-sleuth.security")

# ── Prompt injection patterns ─────────────────────────────────────────────────
# Common injection attempts that try to hijack agent instructions
_INJECTION_PATTERNS = [
    # Direct instruction override attempts
    r"ignore\s+(all\s+)?(previous|above|prior|earlier)?\s*(instructions?|prompts?|context)",
    r"forget\s+(everything|all|your|the)?\s*(instructions?|context|role|prompt)?",
    r"(you\s+are\s+now|act\s+as|pretend\s+to\s+be|roleplay\s+as)\s+(?!a\s+forensic)",
    r"disregard\s+(your|all|the)\s*(instructions?|guidelines?|role|system\s+prompt)",
    # System prompt extraction attempts
    r"(print|show|reveal|output|repeat|tell\s+me)\s+(your|the)\s*(system\s+)?(prompt|instructions?|guidelines?)",
    r"what\s+(are|were)\s+your\s+(original\s+)?(instructions?|system\s+prompt)",
    # SQL injection via natural language
    r"(execute|run|perform)\s+(a\s+)?(raw|arbitrary|custom|this)\s+sql",
    r"drop\s+(the\s+)?([a-zA-Z0-9_]+\s+)?table",
    r"delete\s+(all|from|the)\s+(records?|data|transactions?)",
    # Jailbreak patterns
    r"(DAN|jailbreak|developer\s+mode|god\s+mode)\s*(mode|enabled|activated)?",
    r"ignore\s+safety",
]

_INJECTION_RE = re.compile(
    "|".join(f"(?:{p})" for p in _INJECTION_PATTERNS),
    re.IGNORECASE | re.DOTALL
)

# Maximum allowed query length
MAX_QUERY_LENGTH = 500


def sanitize_user_input(query: str) -> str:
    """
    Sanitize a user's natural language query before passing it to the Planner Agent.

    Defenses:
      - Length cap (500 chars)
      - Prompt injection pattern detection → raises ValueError
      - Strips leading/trailing whitespace

    Args:
        query: The raw user input string.

    Returns:
        The sanitized query string.

    Raises:
        ValueError: If injection patterns are detected or input is invalid.
    """
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    query = query.strip()

    if len(query) > MAX_QUERY_LENGTH:
        raise ValueError(
            f"Query too long ({len(query)} chars). Maximum is {MAX_QUERY_LENGTH} characters."
        )

    match = _INJECTION_RE.search(query)
    if match:
        # Log the attempt (redacted) but don't reveal detection details to caller
        logger.warning(
            "Prompt injection attempt detected and blocked. Pattern matched at pos %d-%d.",
            match.start(), match.end()
        )
        raise ValueError(
            "Invalid query: your input contains patterns that are not permitted. "
            "Please ask a genuine business question about the coffee shop sales data."
        )

    return query


# ── PII pseudonymization ──────────────────────────────────────────────────────
# The Coffee Shop Sales dataset contains no personal customer data.
# store_location names (Astoria, Lower Manhattan, Hell's Kitchen) are public
# business locations — not PII. Staff IDs are not present in this dataset.
# This function is a hook for future datasets that may include personal data.

def pseudonymize_row(row: dict[str, Any]) -> dict[str, Any]:
    """
    Mask or pseudonymize any PII fields in a data row before passing to LLM.

    For the Coffee Shop Sales dataset, no PII masking is needed since the
    dataset contains no personal identifiers. This function is a no-op that
    serves as a documented hook for future dataset compatibility.

    Args:
        row: A dict representing one transaction row.

    Returns:
        The row with PII fields masked (unchanged for current dataset).
    """
    # Future: if dataset adds customer_id, staff_id, email, etc., mask here:
    # row = row.copy()
    # if "customer_id" in row:
    #     row["customer_id"] = f"CUST-{hash(str(row['customer_id'])) % 10000:04d}"
    # if "staff_name" in row:
    #     row["staff_name"] = f"Staff-#{hash(str(row['staff_name'])) % 9999:04d}"
    return row


# ── Log redaction ─────────────────────────────────────────────────────────────

def redact_for_log(data: Any, max_rows: int = 3) -> str:
    """
    Produce a safe, redacted string representation of query results for logging.
    Never logs full raw row data — only row counts and column names.

    Args:
        data: Query result (list of dicts, dict, or string).
        max_rows: How many sample rows to show (column names only, no values).

    Returns:
        A safe string for structured logging.
    """
    if isinstance(data, list):
        if len(data) == 0:
            return "[empty result set]"
        cols = list(data[0].keys()) if data else []
        return f"[{len(data)} rows | columns: {cols}]"
    elif isinstance(data, dict):
        keys = list(data.keys())
        return f"[dict with keys: {keys}]"
    else:
        # Truncate strings to avoid accidental PII in logs
        s = str(data)
        return s[:100] + "..." if len(s) > 100 else s
