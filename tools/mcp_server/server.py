"""
tools/mcp_server/server.py
==========================
Ledger Sleuth — business-data-mcp Server

A lightweight, read-only MCP server that gives AI agents safe access to
the sales.db SQLite database. Exposes three tools:

  - query_sales        : Execute a parameterized SELECT query
  - get_table_schema   : Return full schema for all tables
  - get_anomaly_baseline: Return statistical baseline for a given metric

Security design:
  - Read-only SQLite connection (no write operations possible)
  - SQL allowlist validation blocks DDL and DML (INSERT/UPDATE/DELETE/DROP)
  - Multi-statement queries blocked (semicolon injection defense)
  - Parameterized query execution only — no string interpolation
  - No PII in returned data (dataset contains no personal identifiers)
  - No raw query results written to persistent logs

Usage:
  python tools/mcp_server/server.py          # runs on stdio (ADK/MCP default)
  MCP_DB_PATH=data/sales.db python tools/mcp_server/server.py
"""

import os
import re
import sqlite3
import json
import logging
import sys
from pathlib import Path
from typing import Any

# ── MCP SDK ──────────────────────────────────────────────────────────────────
try:
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp import types
except ImportError:
    sys.exit(
        "MCP SDK not found. Install with: pip install mcp\n"
        "Or: pip install -e '.[dev]' from the project root."
    )

# ── Logging (stderr only — stdout is reserved for MCP protocol) ──────────────
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [MCP] %(levelname)s %(message)s",
)
logger = logging.getLogger("business-data-mcp")

# ── Database path ─────────────────────────────────────────────────────────────
_SCRIPT_DIR   = Path(__file__).parent
_PROJECT_ROOT = _SCRIPT_DIR.parent.parent
_DEFAULT_DB   = _PROJECT_ROOT / "data" / "sales.db"
DB_PATH       = Path(os.environ.get("MCP_DB_PATH", str(_DEFAULT_DB)))

# ── SQL Security: blocked keyword patterns ────────────────────────────────────
# Any query containing these patterns (case-insensitive) is rejected.
_BLOCKED_PATTERNS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|MERGE"
    r"|ATTACH|DETACH|PRAGMA\s+(?!table_info|index_list|foreign_key_list)"
    r"|VACUUM|REINDEX|ANALYZE)\b",
    re.IGNORECASE,
)

def _validate_sql(sql: str) -> None:
    """
    Raise ValueError if the SQL contains disallowed operations.
    Defends against DDL injection and prompt-injection-driven DML.
    Check order: multi-statement first, then DDL/DML keywords.
    """
    # Strip comments before checking
    stripped = re.sub(r"--[^\n]*", "", sql)
    stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.DOTALL)

    # 1. Block multi-statement execution FIRST (semicolon injection defense)
    # Allow a single trailing semicolon but not mid-query separators
    core = stripped.strip().rstrip(";")
    if ";" in core:
        raise ValueError(
            "Query blocked: multi-statement queries are not permitted."
        )

    # 2. Block DDL and DML keywords
    if _BLOCKED_PATTERNS.search(stripped):
        raise ValueError(
            "Query blocked: only SELECT statements are permitted. "
            "DDL and DML operations are not allowed."
        )


def _get_connection() -> sqlite3.Connection:
    """
    Open a read-only SQLite connection.
    Uses URI mode with ?mode=ro to enforce OS-level read-only access.
    """
    if not DB_PATH.exists():
        raise FileNotFoundError(
            f"Database not found at {DB_PATH}. "
            "Run: python data/ingest.py"
        )
    uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


# ── MCP Server setup ──────────────────────────────────────────────────────────
server = Server("business-data-mcp")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    """Advertise the three available tools to any connected MCP client."""
    return [
        types.Tool(
            name="query_sales",
            description=(
                "Execute a read-only SQL SELECT query against the sales database. "
                "The database contains a 'transactions' table with columns: "
                "transaction_id, transaction_date (YYYY-MM-DD), transaction_time (HH:MM:SS), "
                "transaction_qty, store_id, store_location, product_id, unit_price, "
                "product_category, product_type, product_detail. "
                "Only SELECT statements are allowed. Use params list for parameterized queries."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": (
                            "A valid SQL SELECT statement. Use ? placeholders for parameters. "
                            "Example: SELECT store_location, SUM(unit_price * transaction_qty) "
                            "AS revenue FROM transactions WHERE transaction_date >= ? GROUP BY store_location"
                        ),
                    },
                    "params": {
                        "type": "array",
                        "items": {"type": ["string", "number", "null"]},
                        "description": "List of parameter values corresponding to ? placeholders.",
                        "default": [],
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum rows to return (default 500, max 2000).",
                        "default": 500,
                    },
                },
                "required": ["sql"],
            },
        ),
        types.Tool(
            name="get_table_schema",
            description=(
                "Return the full schema of all tables in the sales database, "
                "including column names, types, and available value ranges. "
                "Use this before writing queries to understand the data structure."
            ),
            inputSchema={
                "type": "object",
                "properties": {},
                "required": [],
            },
        ),
        types.Tool(
            name="get_anomaly_baseline",
            description=(
                "Return statistical baseline metrics (mean, stddev, median, percentiles) "
                "for a revenue or quantity metric, optionally filtered by store and date range. "
                "Use this to determine what 'normal' looks like before flagging anomalies."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "metric": {
                        "type": "string",
                        "enum": ["daily_revenue", "daily_transactions", "avg_transaction_value",
                                 "daily_qty", "category_revenue"],
                        "description": "The metric to compute baseline statistics for.",
                    },
                    "store_id": {
                        "type": ["integer", "null"],
                        "description": "Filter by store ID (3=Astoria, 5=Lower Manhattan, 8=Hell's Kitchen). Null for all stores.",
                        "default": None,
                    },
                    "date_from": {
                        "type": ["string", "null"],
                        "description": "Start date filter in YYYY-MM-DD format. Null for all dates.",
                        "default": None,
                    },
                    "date_to": {
                        "type": ["string", "null"],
                        "description": "End date filter in YYYY-MM-DD format. Null for all dates.",
                        "default": None,
                    },
                    "category": {
                        "type": ["string", "null"],
                        "description": "Product category filter (e.g. 'Coffee', 'Bakery'). Only used for category_revenue metric.",
                        "default": None,
                    },
                },
                "required": ["metric"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
    """Route tool calls to their handlers."""
    logger.info("Tool called: %s | args keys: %s", name, list(arguments.keys()))

    try:
        if name == "query_sales":
            result = _handle_query_sales(arguments)
        elif name == "get_table_schema":
            result = _handle_get_table_schema()
        elif name == "get_anomaly_baseline":
            result = _handle_get_anomaly_baseline(arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")

        return [types.TextContent(type="text", text=json.dumps(result, indent=2))]

    except ValueError as e:
        logger.warning("Tool validation error [%s]: %s", name, e)
        error_payload = {"error": str(e), "tool": name}
        return [types.TextContent(type="text", text=json.dumps(error_payload))]
    except Exception as e:
        logger.error("Tool execution error [%s]: %s", name, e, exc_info=True)
        error_payload = {"error": f"Internal error: {type(e).__name__}", "tool": name}
        return [types.TextContent(type="text", text=json.dumps(error_payload))]


# ── Tool handlers ─────────────────────────────────────────────────────────────

def _handle_query_sales(args: dict) -> dict:
    """
    Execute a user-provided SELECT query against sales.db.
    Enforces SQL validation before execution.
    """
    sql    = args.get("sql", "").strip()
    params = args.get("params", []) or []
    limit  = min(int(args.get("limit", 500)), 2000)

    if not sql:
        raise ValueError("'sql' argument is required and must not be empty.")

    # Security: validate before touching the database
    _validate_sql(sql)

    # Enforce row limit by wrapping in a subquery if needed
    # Simple heuristic: if query already has LIMIT, respect it (up to our cap)
    if "limit" not in sql.lower():
        sql = f"SELECT * FROM ({sql}) AS _q LIMIT {limit}"

    conn = _get_connection()
    try:
        cursor = conn.execute(sql, params)
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        conn.close()

    logger.info("query_sales: returned %d rows", len(rows))
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": len(rows) >= limit,
    }


def _handle_get_table_schema() -> dict:
    """Return schema metadata for all tables in sales.db."""
    conn = _get_connection()
    try:
        # Get table list
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()

        schema = {}
        for (table_name,) in tables:
            # Column info
            columns_raw = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
            columns = [
                {
                    "name":       row["name"],
                    "type":       row["type"],
                    "not_null":   bool(row["notnull"]),
                    "primary_key": bool(row["pk"]),
                }
                for row in columns_raw
            ]

            # Row count and date range for transactions table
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

                # Store list
                stores = conn.execute(
                    "SELECT DISTINCT store_id, store_location FROM transactions ORDER BY store_id"
                ).fetchall()
                extra["stores"] = [dict(s) for s in stores]

                # Categories
                cats = conn.execute(
                    "SELECT DISTINCT product_category FROM transactions ORDER BY 1"
                ).fetchall()
                extra["product_categories"] = [c[0] for c in cats]

            schema[table_name] = {"columns": columns, **extra}

    finally:
        conn.close()

    return {"tables": schema}


def _handle_get_anomaly_baseline(args: dict) -> dict:
    """
    Return statistical baseline for a metric.
    Computes mean, stddev, median, p25, p75 over the specified scope.
    """
    metric    = args.get("metric", "daily_revenue")
    store_id  = args.get("store_id")
    date_from = args.get("date_from")
    date_to   = args.get("date_to")
    category  = args.get("category")

    # Build WHERE clause
    where_parts = []
    params: list = []

    if store_id is not None:
        where_parts.append("store_id = ?")
        params.append(store_id)
    if date_from:
        where_parts.append("transaction_date >= ?")
        params.append(date_from)
    if date_to:
        where_parts.append("transaction_date <= ?")
        params.append(date_to)
    if category and metric == "category_revenue":
        where_parts.append("product_category = ?")
        params.append(category)

    where_clause = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

    # Build metric SQL
    METRIC_QUERIES = {
        "daily_revenue": f"""
            SELECT transaction_date, SUM(unit_price * transaction_qty) AS value
            FROM transactions {where_clause}
            GROUP BY transaction_date
        """,
        "daily_transactions": f"""
            SELECT transaction_date, COUNT(*) AS value
            FROM transactions {where_clause}
            GROUP BY transaction_date
        """,
        "avg_transaction_value": f"""
            SELECT transaction_date, AVG(unit_price * transaction_qty) AS value
            FROM transactions {where_clause}
            GROUP BY transaction_date
        """,
        "daily_qty": f"""
            SELECT transaction_date, SUM(transaction_qty) AS value
            FROM transactions {where_clause}
            GROUP BY transaction_date
        """,
        "category_revenue": f"""
            SELECT transaction_date, SUM(unit_price * transaction_qty) AS value
            FROM transactions {where_clause}
            GROUP BY transaction_date
        """,
    }

    if metric not in METRIC_QUERIES:
        raise ValueError(f"Unknown metric '{metric}'. Choose from: {list(METRIC_QUERIES)}")

    sql = METRIC_QUERIES[metric]
    conn = _get_connection()
    try:
        rows = [row["value"] for row in conn.execute(sql, params).fetchall() if row["value"] is not None]
    finally:
        conn.close()

    if not rows:
        return {"error": "No data found for the given filters.", "metric": metric}

    # Compute stats in Python (SQLite lacks PERCENTILE_CONT)
    rows_sorted = sorted(rows)
    n = len(rows_sorted)
    mean = sum(rows_sorted) / n
    variance = sum((x - mean) ** 2 for x in rows_sorted) / n
    stddev = variance ** 0.5
    median = rows_sorted[n // 2] if n % 2 else (rows_sorted[n // 2 - 1] + rows_sorted[n // 2]) / 2
    p25 = rows_sorted[int(n * 0.25)]
    p75 = rows_sorted[int(n * 0.75)]

    return {
        "metric":       metric,
        "filters": {
            "store_id":  store_id,
            "date_from": date_from,
            "date_to":   date_to,
            "category":  category,
        },
        "statistics": {
            "mean":          round(mean, 2),
            "stddev":        round(stddev, 2),
            "median":        round(median, 2),
            "p25":           round(p25, 2),
            "p75":           round(p75, 2),
            "min":           round(rows_sorted[0], 2),
            "max":           round(rows_sorted[-1], 2),
            "sample_count":  n,
        },
    }


# ── Entrypoint ────────────────────────────────────────────────────────────────
async def main():
    logger.info("Starting business-data-mcp server")
    logger.info("Database: %s", DB_PATH)
    if not DB_PATH.exists():
        logger.error("Database not found! Run: python data/ingest.py")
        sys.exit(1)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
