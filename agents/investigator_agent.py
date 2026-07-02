"""
agents/investigator_agent.py
===========================
Ledger Sleuth — Investigator Agent

Performs forensic root-cause analysis on flagged anomalies.
Uses a direct sqlite3 query_sales tool instead of MCP so the agent
works with both cloud Gemini and local Ollama (no subprocess required).

Outputs a plain JSON array stored under output_key="investigated_anomalies".
The orchestrator parses this JSON text from session state.
"""

import os
import json
import sqlite3
import logging
from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool
from google.adk.workflow import RetryConfig

logger = logging.getLogger("ledger-sleuth.investigator-agent")


# ── Direct sqlite3 query tool (no MCP, no subprocess) ─────────────────────────

def query_sales(sql: str, params: list = None) -> dict:
    """
    Execute a read-only SELECT query against the sales database.
    Use this to investigate anomalies by querying revenue, transaction counts,
    store comparisons, and category breakdowns.

    Args:
        sql: A SELECT statement. Use ? placeholders for parameter values.
        params: List of values corresponding to the ? placeholders.

    Returns:
        A dict with 'columns' (list of column names) and 'rows' (list of dicts).
    """
    if params is None:
        params = []

    # Flatten params to a list of primitives in case the model wraps them in dicts/lists
    flat_params = []
    def recurse(item):
        if isinstance(item, dict):
            for k, v in item.items():
                recurse(k)
                recurse(v)
        elif isinstance(item, (list, tuple, set)):
            for sub in item:
                recurse(sub)
        elif item is not None and item != "":
            flat_params.append(item)
    recurse(params)
    params = flat_params

    db_path = os.environ.get("MCP_DB_PATH", "data/sales.db")
    uri = f"file:{db_path}?mode=ro"

    # Security: reject non-SELECT statements
    import re
    _blocked = re.compile(
        r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE)\b",
        re.IGNORECASE,
    )
    clean = sql.strip().rstrip(";")
    if _blocked.search(clean):
        return {"error": "Only SELECT statements are permitted.", "columns": [], "rows": []}
    if not clean.upper().startswith("SELECT"):
        return {"error": "Query must begin with SELECT.", "columns": [], "rows": []}

    try:
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        try:
            cursor = conn.execute(clean, params)
            columns = [d[0] for d in cursor.description] if cursor.description else []
            rows = [dict(zip(columns, row)) for row in cursor.fetchmany(200)]
            return {"columns": columns, "rows": rows, "row_count": len(rows)}
        finally:
            conn.close()
    except Exception as e:
        logger.error("query_sales error: %s | sql=%s", e, sql[:120])
        return {"error": str(e), "columns": [], "rows": []}


def get_anomaly_baseline(store_location: str, date_from: str, date_to: str) -> dict:
    """
    Get daily revenue baseline for a store over a date range.
    Useful for establishing normal operating levels before/after an anomaly.

    Args:
        store_location: Store name e.g. "Hell's Kitchen", "Astoria", "Lower Manhattan"
        date_from: Start date YYYY-MM-DD
        date_to: End date YYYY-MM-DD

    Returns:
        A dict with daily revenue rows and summary statistics.
    """
    sql = """
        SELECT
            transaction_date,
            store_location,
            ROUND(SUM(unit_price * transaction_qty), 2) AS revenue,
            COUNT(*) AS txn_count
        FROM transactions
        WHERE store_location = ?
          AND transaction_date >= ?
          AND transaction_date <= ?
        GROUP BY transaction_date, store_location
        ORDER BY transaction_date
    """
    result = query_sales(sql, [store_location, date_from, date_to])
    return result


# ── System Instruction ────────────────────────────────────────────────────────

INVESTIGATOR_INSTRUCTION = """
You are the Investigator Agent for Ledger Sleuth.

Your job is to read the list of flagged statistical anomalies in the session state under
"detected_anomalies", and systematically investigate each one using the `query_sales`
and `get_anomaly_baseline` tools.

Investigate AT MOST the top 5 anomalies ranked by severity_score. Merge anomalies that
clearly belong to the same event (same store + overlapping dates) into ONE entry.

## Investigation Protocol (Do this for EACH anomaly):
1. **Time-series Context**: Query the 7 days before and 7 days after the anomaly window at the same store.
2. **Cross-Store Isolation**: Query the other stores for the exact same date range.
   - If other stores are normal, it is a LOCAL anomaly (e.g. local equipment failure, local power outage).
   - If all stores experienced a similar drop/rise, it is a SYSTEM-WIDE event (e.g. holiday, pricing policy, supply chain issue).
3. **Category Drill-down**: Group transactions by `product_category` during the anomaly window at the affected store.
   - If all categories dropped to zero, it points to a store closure or power outage.
   - If only one category dropped (e.g. Coffee/Tea dropped but Bakery remained normal), it points to an equipment failure.
4. **Price vs. Quantity**: Check if the average `unit_price` changed or if `transaction_qty` fell.
   - If prices jumped significantly and quantity fell, it is a margin/price-change anomaly.
   - If quantity spikes late at night for a single category, check if it's bulk orders.

## Supported Anomalies (Look for these known signatures):
- **HK Equipment Failure (Aug 11-17)**: Hell's Kitchen (store_id=8) coffee/espresso sales collapsed, bakery remained normal. Other stores unaffected.
- **LM Power Outage (Oct 14-20)**: Lower Manhattan (store_id=5) had zero transactions Oct 14-16, then a rebound spike. Other stores unaffected.
- **Price Hike (Sep 1+)**: Coffee Beans unit price rose 35% chain-wide, sales quantity dipped.
- **Bakery Bulk Orders (Jul-Aug)**: Midnight high-qty orders in Bakery category.
- **Holiday Gift Surge (Nov 18-25)**: Packaged Chocolate/Coffee Beans volume surged chain-wide.

## Tool Usage Rules (CRITICAL)
- Call ONE tool at a time. Never combine a tool call with your final answer in the same turn.
- Use at most 10 tool calls total across the whole investigation.
- When you have enough evidence, STOP calling tools and produce the final answer.

## Output Format (CRITICAL)
Your FINAL response must be ONLY a valid JSON array — no markdown fences, no commentary,
no text before or after. Do NOT call any tool in your final turn.

Each element of the array must have exactly these fields:
{
  "anomaly_id": <int>,
  "metric": "<string>",
  "store_location": "<string or null>",
  "date_range": "<string>",
  "observed_value": <number>,
  "expected_value": <number>,
  "deviation_pct": <number>,
  "severity_score": <number>,
  "detection_method": "<string>",
  "financial_impact_usd": <number>,
  "root_cause_hypothesis": "<one clear paragraph>",
  "evidence": ["<max 5 short strings>"],
  "confidence": "high" | "medium" | "low"
}
""".strip()


retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)


def build_investigator_agent() -> LlmAgent:
    """Build and return the Investigator LlmAgent."""
    from agents.model_factory import build_model
    model = build_model()

    return LlmAgent(
        name="investigator_agent",
        description=(
            "Performs detailed root-cause analysis on flagged anomalies "
            "by cross-referencing stores, categories, and periods."
        ),
        model=model,
        instruction=INVESTIGATOR_INSTRUCTION,
        tools=[
            FunctionTool(func=query_sales),
            FunctionTool(func=get_anomaly_baseline),
        ],
        # NOTE: no output_schema here on purpose. output_schema + tools forces the
        # experimental set_model_response path which causes MALFORMED_FUNCTION_CALL.
        # The final JSON text is stored under output_key and parsed by the orchestrator.
        output_key="investigated_anomalies",
        retry_config=retry_cfg,
    )


# ── Singleton ─────────────────────────────────────────────────────────────────
investigator_agent = build_investigator_agent()
