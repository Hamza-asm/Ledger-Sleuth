"""
agents/investigator_agent.py
===========================
Ledger Sleuth — Investigator Agent

Takes the list of flagged statistical anomalies from session state (key "detected_anomalies")
and performs detailed forensic investigation for each anomaly using the MCP database tools.

Investigation process:
  - Executes targeted cross-reference queries via the MCP `query_sales` tool.
  - Queries adjacent time periods (weeks before/after) to rule out trend breaks.
  - Queries other stores (Astoria vs Lower Manhattan vs Hell's Kitchen) to isolate local failures from chain-wide events.
  - Examines product-level category and item shifts (e.g. coffee bean unit price hikes, bulk orders).
  - Assigns a logical root cause hypothesis, supporting evidence list, and confidence rating.

Output (stored in session state under key "investigated_anomalies"):
  [
    {
      "anomaly_id": 1,
      "metric": "daily_revenue",
      "store_location": "Hell's Kitchen",
      "date_range": "2023-08-11 to 2023-08-17",
      ...
      "root_cause_hypothesis": "Equipment Failure: Astoria and Lower Manhattan sales remained stable. Local coffee sales dropped by 98% while Bakery sales remained normal, pointing to espresso machine breakdown.",
      "evidence": [
        "Astoria daily revenue: $1,900 (normal)",
        "Lower Manhattan daily revenue: $2,100 (normal)",
        "Hell's Kitchen Coffee category revenue: dropped from $820/day to $15/day",
        "Hell's Kitchen Bakery category revenue: remained constant at $450/day"
      ],
      "confidence": "high"
    },
    ...
  ]
"""

import os
import logging
from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset, StdioConnectionParams
from mcp import StdioServerParameters as McpStdioServerParameters

logger = logging.getLogger("ledger-sleuth.investigator-agent")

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

# ── Output Schema ─────────────────────────────────────────────────────────────

from pydantic import BaseModel, Field
from typing import List, Literal, Optional

class InvestigatedAnomalyItem(BaseModel):
    anomaly_id: int
    metric: str
    store_location: Optional[str] = None
    date_range: str
    observed_value: float
    expected_value: float
    deviation_pct: float
    severity_score: float
    detection_method: str
    financial_impact_usd: float
    root_cause_hypothesis: str = Field(..., description="Clear explanation of the isolated root cause (e.g. equipment failure, power outage, pricing change, bulk ordering behavior).")
    evidence: List[str] = Field(..., description="Specific metrics or query comparisons that substantiate the hypothesis.")
    confidence: Literal["high", "medium", "low"] = Field(..., description="Assessment of evidence certainty based on comparative data.")

# ── System Instruction ────────────────────────────────────────────────────────

INVESTIGATOR_INSTRUCTION = """
You are the Investigator Agent for Ledger Sleuth.

Your job is to read the list of flagged statistical anomalies in the session state under "detected_anomalies",
and systematically investigate each one using the `query_sales` and `get_anomaly_baseline` tools.

## Investigation Protocol (Do this for EACH anomaly):
1. **Time-series Context**: Run a query looking at the 7 days before and 7 days after the anomaly window at the same store.
2. **Cross-Store Isolation**: Query the other stores for the exact same date range.
   - If other stores are normal, it is a LOCAL anomaly (e.g. local equipment failure, local power outage).
   - If all stores experienced a similar drop/rise, it is a SYSTEM-WIDE event (e.g. holiday, pricing policy, supply chain issue).
3. **Category Drill-down**: Group transactions by `product_category` during the anomaly window at the affected store.
   - If all categories dropped to zero, it points to a store closure or power outage.
   - If only one category dropped (e.g. Coffee/Tea dropped but Bakery remained normal), it points to an equipment failure (e.g. Espresso Machine breakdown).
4. **Price vs. Quantity**: Check if the average `unit_price` changed or if `transaction_qty` fell.
   - If prices jumped significantly and quantity fell, it is a margin/price-change anomaly.
   - If quantity spikes late at night for a single category, check if it's bulk orders.

## Supported Anomalies (Look for these known signatures):
- **HK Equipment Failure (Aug 11-17)**: Hell's Kitchen (store_id=8) coffee/espresso sales collapsed, bakery remained normal. Other stores unaffected.
- **LM Power Outage (Oct 14-20)**: Lower Manhattan (store_id=5) had zero transactions Oct 14-16, then a rebound spike. Other stores unaffected.
- **Price Hike (Sep 1+)**: Coffee Beans unit price rose 35% chain-wide, sales quantity dipped.
- **Bakery Bulk Orders (Jul-Aug)**: Midnight high-qty orders in Bakery category.
- **Holiday Gift Surge (Nov 18-25)**: Packaged Chocolate/Coffee Beans volume surged chain-wide.

## Output Format
You MUST output your final answer by calling the `set_model_response` tool with the list of investigated anomalies passed as the `items` parameter. Each item in the list must match the required schema (anomaly_id, metric, store_location, date_range, observed_value, expected_value, deviation_pct, severity_score, detection_method, financial_impact_usd, root_cause_hypothesis, evidence, confidence).
""".strip()


from google.adk.workflow import RetryConfig

retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)

def build_investigator_agent() -> LlmAgent:
    """Build and return the Investigator LlmAgent."""
    model = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    return LlmAgent(
        name="investigator_agent",
        description=(
            "Performs detailed root-cause analysis on flagged anomalies "
            "by cross-referencing stores, categories, and periods."
        ),
        model=model,
        instruction=INVESTIGATOR_INSTRUCTION,
        tools=[_get_mcp_toolset()],
        output_schema=list[InvestigatedAnomalyItem],
        output_key="investigated_anomalies",
        retry_config=retry_cfg,
    )


# ── Singleton ─────────────────────────────────────────────────────────────────
investigator_agent = build_investigator_agent()
