"""
agents/sql_agent.py
===================
Ledger Sleuth — SQL Agent

Translates the task plan into safe, parameterized SQL. The live schema tool was
removed from the agent (schema is static and already embedded in the instruction);
this lets output_schema use native structured output instead of the fragile
set_model_response function-call path.
"""

import os
import re
import json
from google.adk.agents import LlmAgent
from google.adk.workflow import RetryConfig

# ── Blocked SQL patterns (same as MCP server — defense in depth) ──────────────
_BLOCKED_PATTERNS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|MERGE|ATTACH|DETACH)\b",
    re.IGNORECASE,
)

retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)

from pydantic import BaseModel, Field
from typing import List, Any

class SQLQueryItem(BaseModel):
    step_id: int
    description: str
    sql: str = Field(..., description="A valid parameterized SELECT statement with ? placeholders.")
    params: List[Any] = Field(..., description="Values corresponding to the ? placeholders in the SELECT statement. E.g. ['$store_id', 'Hell\\'s Kitchen', '2023-08-01', '2023-08-31'].")
    result_alias: str = Field(..., description="Short snake_case name for this result set.")

class SQLQueries(BaseModel):
    queries: List[SQLQueryItem] = Field(..., description="List of generated SQL query items.")

# ── System instruction ────────────────────────────────────────────────────────
SQL_AGENT_INSTRUCTION = """
You are the SQL Agent for Ledger Sleuth, a forensic business intelligence system.

You will receive a structured task plan (JSON) in the session state under the key "task_plan".
Your job is to translate EACH step in that plan into a precise, parameterized SQL SELECT query
against the sales database.

## Database Schema
Table: transactions
Columns:
  - transaction_id     INTEGER
  - transaction_date   TEXT (format: YYYY-MM-DD)
  - transaction_time   TEXT (format: HH:MM:SS)
  - transaction_qty    INTEGER
  - store_id           INTEGER (3=Astoria, 5=Lower Manhattan, 8=Hell's Kitchen)
  - store_location     TEXT
  - product_id         INTEGER
  - unit_price         REAL
  - product_category   TEXT
  - product_type       TEXT
  - product_detail     TEXT

Revenue formula: unit_price * transaction_qty

## SQL Rules (CRITICAL — violation will cause downstream errors)
1. ONLY write SELECT statements. Never INSERT, UPDATE, DELETE, DROP, ALTER, CREATE.
2. Always use ? placeholders for filter values. Never interpolate values directly in SQL strings.
3. Always include ROUND(SUM(unit_price * transaction_qty), 2) for revenue calculations.
4. When comparing periods, use date string comparisons: transaction_date >= ? AND transaction_date <= ?
5. Group by transaction_date for daily granularity.
6. Group by strftime('%Y-%m', transaction_date) for monthly granularity.
7. Always include ORDER BY on date or revenue columns.
8. Use CASE WHEN for period comparisons in a single query where appropriate.
9. For "compare stores" steps, GROUP BY store_location.
10. For "check category" steps, include product_category in GROUP BY.
11. Always alias computed columns with meaningful names (e.g., AS revenue, AS txn_count).
12. DO NOT add LIMIT clauses — the MCP server handles limits.
13. ALWAYS include store_location (and store_id if filtering by store) and product_category (if filtering by category) in the SELECT clause so that downstream analysis can identify the locations and categories of the anomalies.

## Task Plan Access
The task plan is available in session state as: {task_plan}

## Output Format
Return ONLY a valid JSON object matching the required schema (containing a "queries" array of step_id, description, sql, params, result_alias). No extra text, no markdown fences.
""".strip()


def build_sql_agent() -> LlmAgent:
    """Build and return the SQL LlmAgent (structured output, no tools)."""
    from agents.model_factory import build_model
    model = build_model()

    return LlmAgent(
        name="sql_agent",
        description=(
            "Translates each step of the task plan into a safe, parameterized "
            "SQL SELECT query."
        ),
        model=model,
        instruction=SQL_AGENT_INSTRUCTION,
        output_schema=SQLQueries,
        output_key="sql_queries",  # passed to Analytics Agent
        retry_config=retry_cfg,
    )


# ── SQL post-validation (defense-in-depth) ────────────────────────────────────
def validate_generated_queries(queries: List[dict]) -> List[dict]:
    """
    Validate LLM-generated SQL queries before execution.
    Raises ValueError if any query contains blocked operations.
    Returns the list unchanged if all pass.
    """
    for q in queries:
        sql = q.get("sql", "")
        # Strip comments
        cleaned = re.sub(r"--[^\n]*", "", sql)
        cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
        # Check for multi-statement
        core = cleaned.strip().rstrip(";")
        if ";" in core:
            raise ValueError(
                f"Step {q['step_id']}: multi-statement SQL rejected: {sql[:80]}"
            )
        # Check for DDL/DML
        if _BLOCKED_PATTERNS.search(cleaned):
            raise ValueError(
                f"Step {q['step_id']}: non-SELECT SQL rejected: {sql[:80]}"
            )
    return queries


# ── Singleton ─────────────────────────────────────────────────────────────────
sql_agent = build_sql_agent()
