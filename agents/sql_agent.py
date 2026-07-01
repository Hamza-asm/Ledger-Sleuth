"""
agents/sql_agent.py
===================
Ledger Sleuth — SQL Agent

Reads the structured task plan from session state (produced by PlannerAgent)
and translates each step into a safe, parameterized SQL query against sales.db.

The agent calls the MCP `get_table_schema` tool to get the live schema,
then generates and validates SQL for each plan step.

Output (stored in session state under key "sql_queries"):
  [
    {
      "step_id": 1,
      "description": "Get daily revenue for Hell's Kitchen in August 2023",
      "sql": "SELECT transaction_date, ROUND(SUM(unit_price * transaction_qty), 2) ...",
      "params": ["2023-08-01", "2023-08-31", 8],
      "result_alias": "hk_aug_daily_revenue"
    },
    ...
  ]
"""

import os
import re
import json
from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool
from google.adk.workflow import RetryConfig

# ── Blocked SQL patterns (same as MCP server — defense in depth) ──────────────
_BLOCKED_PATTERNS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|MERGE|ATTACH|DETACH)\b",
    re.IGNORECASE,
)

# ── Local live schema tool (eliminates SQL Agent query-probing) ──────────────
def get_table_schema() -> str:
    """
    Return the schema metadata for all tables in the sales database,
    including column names, types, and ranges.
    """
    import sqlite3
    db_path = os.environ.get("MCP_DB_PATH", "data/sales.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        schema = {}
        for (table_name,) in tables:
            columns_raw = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
            columns = [
                {
                    "name": row["name"],
                    "type": row["type"],
                    "not_null": bool(row["notnull"]),
                    "primary_key": bool(row["pk"]),
                }
                for row in columns_raw
            ]
            
            extra = {}
            if table_name == "transactions":
                stats = conn.execute("""
                    SELECT
                        COUNT(*) as row_count,
                        MIN(transaction_date) as earliest_date,
                        MAX(transaction_date) as latest_date,
                        COUNT(DISTINCT store_id) as store_count,
                        COUNT(DISTINCT product_category) as category_count
                    FROM transactions
                """).fetchone()
                extra = dict(stats)
                
                stores = conn.execute(
                    "SELECT DISTINCT store_id, store_location FROM transactions ORDER BY store_id"
                ).fetchall()
                extra["stores"] = [dict(s) for s in stores]
                
                cats = conn.execute(
                    "SELECT DISTINCT product_category FROM transactions ORDER BY 1"
                ).fetchall()
                extra["product_categories"] = [c[0] for c in cats]
                
            schema[table_name] = {"columns": columns, **extra}
    finally:
        conn.close()
        
    return json.dumps({"tables": schema}, indent=2)

get_table_schema_tool = FunctionTool(get_table_schema, require_confirmation=False)

retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)

from pydantic import BaseModel, Field
from typing import List, Any, Optional

class SQLQueryItem(BaseModel):
    step_id: int
    description: str
    sql: str = Field(..., description="A valid parameterized SELECT statement with ? placeholders.")
    params: List[Any] = Field(..., description="Values corresponding to the ? placeholders in the SELECT statement.")
    result_alias: str = Field(..., description="Short snake_case name for this result set.")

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

## Task Plan Access
The task plan is available in session state as: {task_plan}

## Output Format
You MUST output your final answer by calling the `set_model_response` tool with the list of generated SQL queries passed as the `items` parameter. Each item in the list must match the required schema (step_id, description, sql, params, result_alias).
""".strip()


def build_sql_agent() -> LlmAgent:
    """Build and return the SQL LlmAgent."""
    model = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    return LlmAgent(
        name="sql_agent",
        description=(
            "Translates each step of the task plan into a safe, parameterized "
            "SQL SELECT query. Uses get_table_schema for schema awareness."
        ),
        model=model,
        instruction=SQL_AGENT_INSTRUCTION,
        tools=[get_table_schema_tool],
        output_schema=list[SQLQueryItem],
        output_key="sql_queries",  # passed to Analytics Agent
        retry_config=retry_cfg,
    )


# ── SQL post-validation (defense-in-depth) ────────────────────────────────────
def validate_generated_queries(queries: list[dict]) -> list[dict]:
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
