"""
agents/analytics_agent.py
========================
Ledger Sleuth — Analytics Agent

Reads the generated SQL queries from session state (under key "sql_queries"),
executes them using the business-data-mcp server, runs robust statistical
anomaly detection on the results, and structures the flagged anomalies.

Features:
  - Uses the custom McpToolset to execute the SQL queries.
  - Employs robust Median Absolute Deviation (MAD) modified z-score,
    rolling window trend breaks, and zero-value checks.
  - Outputs a structured list of flagged anomalies to session state (key "detected_anomalies").
"""

import os
import json
import math
import logging
from typing import Any
from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset, StdioConnectionParams
from mcp import StdioServerParameters as McpStdioServerParameters

logger = logging.getLogger("ledger-sleuth.analytics-agent")

# ── Robust Statistics Helper Functions ────────────────────────────────────────

def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    return (s[n // 2] + s[(n - 1) // 2]) / 2


def _mad(values: list[float], med: float) -> float:
    deviations = [abs(v - med) for v in values]
    return _median(deviations)


def run_statistical_anomaly_detection(
    data_json: Any,
    value_key: str = "revenue",
    date_key: str = "transaction_date",
    label_key: str = "store_location",
    rolling_window: int = 14,
) -> str:
    """
    Run statistical anomaly detection over data rows (can be a JSON string or list/dict).
    Returns a JSON string listing all flagged anomalies.
    """
    try:
        if isinstance(data_json, str):
            rows = json.loads(data_json)
        else:
            rows = data_json
    except Exception as e:
        return json.dumps({"error": f"Failed to parse input data: {e}"})

    if not rows:
        return json.dumps({"anomalies": [], "message": "No data rows provided."})

    # Extrapolate numeric values
    values = []
    for r in rows:
        val = r.get(value_key)
        if val is None:
            # Fallback keys
            val = r.get("value") or r.get("revenue") or r.get("txn_count") or r.get("transaction_qty") or 0
        values.append(float(val or 0))

    n = len(values)
    if n < 3:
        return json.dumps({"anomalies": [], "message": "Insufficient data points for analysis."})

    med = _median(values)
    mad = _mad(values, med)
    mad_scale = mad * 1.4826 if mad > 0 else 1.0

    anomalies = []
    anomaly_id = 1

    for i, row in enumerate(rows):
        v = values[i]
        date = row.get(date_key) or row.get("transaction_date") or f"row_{i}"
        label = row.get(label_key) or row.get("store_location") or "Chain-wide"

        detected = False
        method = None
        severity = 0.0

        # 1. Zero / near-zero detection
        if v == 0 or (med > 0 and v < med * 0.05):
            detected = True
            method = "zero_detection"
            severity = 1.0

        # 2. Robust Modified Z-Score
        elif mad_scale > 0:
            modified_z = abs(v - med) / mad_scale
            if modified_z >= 3.5:
                detected = True
                method = "z_score"
                severity = min(1.0, (modified_z - 3.5) / 3.5)

        # 3. Rolling average break (35%+ drop)
        if not detected and i >= rolling_window:
            window_vals = values[max(0, i - rolling_window) : i]
            rolling_med = _median(window_vals)
            if rolling_med > 0:
                drop_pct = (rolling_med - v) / rolling_med
                if drop_pct >= 0.35:
                    detected = True
                    method = "rolling_avg_break"
                    severity = min(1.0, (drop_pct - 0.35) / 0.35)

        if detected:
            deviation_pct = ((v - med) / med * 100) if med != 0 else 0
            financial_impact = abs(v - med)

            anomalies.append({
                "anomaly_id": anomaly_id,
                "metric": value_key,
                "store_location": label,
                "date_range": str(date),
                "observed_value": round(v, 2),
                "expected_value": round(med, 2),
                "deviation_pct": round(deviation_pct, 1),
                "severity_score": round(severity, 3),
                "detection_method": method,
                "financial_impact_usd": round(financial_impact, 2),
            })
            anomaly_id += 1

    return json.dumps({"anomalies": anomalies})


# ── MCP Toolset Factory ───────────────────────────────────────────────────────

def _get_mcp_toolset() -> McpToolset:
    server_script = os.path.join(
        os.path.dirname(__file__), "..", "tools", "mcp_server", "server.py"
    )
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=McpStdioServerParameters(
                command="python",
                args=[server_script],
            )
        )
    )

from pydantic import BaseModel, Field
from typing import List, Literal, Optional

class AnomalyItem(BaseModel):
    anomaly_id: int
    metric: str
    store_location: Optional[str] = None
    date_range: str
    observed_value: float
    expected_value: float
    deviation_pct: float
    severity_score: float = Field(..., description="Normalized score from 0.0 to 1.0")
    detection_method: Literal["z_score", "rolling_avg_break", "zero_detection"]
    financial_impact_usd: float = Field(..., description="Absolute financial variance from expected baseline")

# ── System Instruction ────────────────────────────────────────────────────────

ANALYTICS_INSTRUCTION = """
You are the Analytics Agent for Ledger Sleuth.

Your job is to read the list of SQL queries stored in the session state under "sql_queries",
execute them using the `query_sales` tool, run statistical anomaly detection on the returned
datasets using the `run_statistical_anomaly_detection` tool, and structure the flagged
outliers into a clean JSON array.

## Execution Workflow
For each query in the list:
  1. Call `query_sales` with the query's SQL and parameters.
  2. Take the resulting `rows` list, convert it to JSON format, and pass it to the
     `run_statistical_anomaly_detection` tool.
  3. Extract all anomalies flagged by the tool.
  4. Aggregate and structure all anomalies into a single final list.

Ensure that the output includes the store location and appropriate metric name (e.g. daily_revenue, txn_count).

## Output Format
You MUST output your final answer by calling the `set_model_response` tool with the list of detected anomalies passed as the `items` parameter. Each anomaly item must match the required schema (anomaly_id, metric, store_location, date_range, observed_value, expected_value, deviation_pct, severity_score, detection_method, financial_impact_usd).
""".strip()


def build_analytics_agent() -> LlmAgent:
    """Build and return the Analytics LlmAgent."""
    model = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    # Wrap the statistical detection helper in a FunctionTool
    detection_tool = FunctionTool(
        run_statistical_anomaly_detection,
        require_confirmation=False
    )

    return LlmAgent(
        name="analytics_agent",
        description=(
            "Executes planned queries, runs robust statistical anomaly detection, "
            "and aggregates flagged anomalies."
        ),
        model=model,
        instruction=ANALYTICS_INSTRUCTION,
        tools=[_get_mcp_toolset(), detection_tool],
        output_schema=list[AnomalyItem],
        output_key="detected_anomalies",
    )


# ── Singleton ─────────────────────────────────────────────────────────────────
analytics_agent = build_analytics_agent()
