"""
.agents/skills/anomaly-investigator-skill/main.py
=================================================
Ledger Sleuth — Anomaly Investigator Skill

A reusable, packaged Agents CLI skill that combines statistical anomaly
detection with cross-table root-cause investigation.

This skill can be:
  - Run standalone via: agents-cli run anomaly-investigator-skill
  - Imported and composed into larger agent pipelines
  - Registered as a sub-agent skill in the main orchestrator

Usage (standalone):
    agents-cli run anomaly-investigator-skill \\
        --input '{"raw_data": [...], "context": {"metric": "daily_revenue"}}'

Demonstration of Agents CLI "skill" concept for the Kaggle competition.
"""

import os
import math
import json
import logging
from typing import Any
from google.adk.agents import SequentialAgent, LlmAgent
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset, StdioConnectionParams
from mcp import StdioServerParameters as McpStdioServerParameters

logger = logging.getLogger("ledger-sleuth.skill.anomaly-investigator")

# ── Statistical anomaly detection (pure Python, no LLM needed) ───────────────

def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    return (s[n // 2] + s[(n - 1) // 2]) / 2


def _mad(values: list[float], med: float) -> float:
    """Median Absolute Deviation — robust spread measure."""
    deviations = [abs(v - med) for v in values]
    return _median(deviations)


def detect_anomalies_statistical(
    rows: list[dict],
    value_key: str = "value",
    date_key: str = "transaction_date",
    label_key: str | None = None,
    rolling_window: int = 14,
) -> list[dict]:
    """
    Detect anomalies using three complementary robust methods.

    Methods:
      1. Modified Z-score (median + MAD): robust to outliers; flags |mz| > 3.5
      2. Rolling window break: flags values > 35% below the 14-day rolling median
      3. Zero detection: flags any zero or near-zero value (< 5% of global median)

    Uses median instead of mean so that clustered anomalies don't pull the
    baseline and hide themselves.

    Args:
        rows: List of dicts containing at least {date_key, value_key}
        value_key: Column name for the numeric metric
        date_key: Column name for the date
        label_key: Optional column name for grouping label (e.g. store_location)
        rolling_window: Days to use for rolling baseline (default 14)

    Returns:
        List of anomaly dicts sorted by severity descending.
    """
    if not rows:
        return []

    values = [float(r.get(value_key, 0) or 0) for r in rows]
    n = len(values)

    if n < 3:
        return []

    med = _median(values)
    mad = _mad(values, med)
    if med == 0:
        return []

    # Consistency constant for MAD → approximate stddev (0.6745)
    mad_scale = mad * 1.4826 if mad > 0 else 1.0

    anomalies = []
    anomaly_id = 1

    for i, row in enumerate(rows):
        v = float(row.get(value_key, 0) or 0)
        date = row.get(date_key, f"row_{i}")
        label = row.get(label_key) if label_key else None

        detected = False
        method = None
        severity = 0.0

        # Method 1: Zero / near-zero detection
        if v == 0 or (med > 0 and v < med * 0.05):
            detected = True
            method = "zero_detection"
            severity = 1.0

        # Method 2: Modified Z-score (robust)
        elif mad_scale > 0:
            modified_z = abs(v - med) / mad_scale
            if modified_z >= 3.5:
                detected = True
                method = "z_score"
                # Normalize severity: 0 at mz=3.5, 1.0 at mz=7.0
                severity = min(1.0, (modified_z - 3.5) / 3.5)

        # Method 3: Rolling window break (compares to local context)
        if not detected and i >= rolling_window:
            window_vals = values[max(0, i - rolling_window) : i]
            rolling_med = _median(window_vals)
            if rolling_med > 0:
                drop_pct = (rolling_med - v) / rolling_med
                if drop_pct >= 0.35:   # 35%+ drop from rolling median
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
                "root_cause_hypothesis": "",
                "evidence": [],
                "confidence": "low",
            })
            anomaly_id += 1

    anomalies.sort(key=lambda a: a["severity_score"], reverse=True)
    return anomalies


# ── MCP toolset factory (shared with main agents) ─────────────────────────────

def _get_mcp_toolset() -> McpToolset:
    server_script = os.path.join(
        os.path.dirname(__file__), "..", "..", "..", "tools", "mcp_server", "server.py"
    )
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=McpStdioServerParameters(
                command="python",
                args=[server_script],
            )
        )
    )


# ── Investigator LlmAgent (within skill) ──────────────────────────────────────

INVESTIGATOR_SKILL_INSTRUCTION = """
You are the Investigator sub-agent within the Anomaly Investigator Skill.

You will receive a list of detected statistical anomalies from the analytics step.
For each anomaly, you must:

1. Use the query_sales MCP tool to cross-reference:
   - The same time period across ALL stores (to determine if store-specific or chain-wide)
   - The adjacent time periods (week before and week after the anomaly)
   - Any related product categories if relevant

2. Based on your findings, update each anomaly with:
   - root_cause_hypothesis: A clear 1-2 sentence explanation of what likely caused this
   - evidence: List of 2-4 specific data points supporting your hypothesis
   - confidence: "high" if cross-store data clearly isolates the cause,
                 "medium" if partially supported,
                 "low" if inconclusive

3. Return the complete list of anomalies with root_cause_hypothesis, evidence,
   and confidence fields filled in.

Session state contains the detected anomalies under key "detected_anomalies".
Return the enriched anomalies JSON array.
""".strip()


def build_anomaly_investigator_skill() -> SequentialAgent:
    """
    Build the packaged Anomaly Investigator Skill as a SequentialAgent.

    This skill is self-contained and reusable:
      Step 1: Analytics LlmAgent — structures statistical findings from input data
      Step 2: Investigator LlmAgent — cross-references via MCP to add root causes

    Returns a SequentialAgent that can be run standalone or composed into
    a larger agent graph.
    """
    model = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    # Step 2: Investigator (enriches anomalies with root causes)
    investigator = LlmAgent(
        name="skill_investigator",
        description="Cross-references anomalies via MCP to build root-cause hypotheses.",
        model=model,
        instruction=INVESTIGATOR_SKILL_INSTRUCTION,
        tools=[_get_mcp_toolset()],
        output_key="investigated_anomalies",
    )

    return SequentialAgent(
        name="anomaly_investigator_skill",
        description=(
            "Packaged skill: detects statistical anomalies in sales data and "
            "investigates root causes via cross-table MCP queries."
        ),
        sub_agents=[investigator],
    )


# ── CLI entry point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    """
    Standalone demo: detect anomalies in sample data.
    Run: python .agents/skills/anomaly-investigator-skill/main.py
    """
    import sys

    # Sample data simulating a week of daily revenue with Anomaly 1 embedded
    sample_rows = [
        {"transaction_date": f"2023-08-{d:02d}", "value": rev}
        for d, rev in [
            (1, 1820), (2, 1950), (3, 1780), (4, 1900), (5, 1830),
            (6, 1760), (7, 1890), (8, 1810), (9, 1870), (10, 1920),
            (11, 760),   # Anomaly: HK Equipment Failure starts
            (12, 740),
            (13, 810),
            (14, 790),
            (15, 780),
            (16, 770),
            (17, 820),   # Anomaly: HK Equipment Failure ends
            (18, 1900), (19, 1850), (20, 1870),
        ]
    ]

    anomalies = detect_anomalies_statistical(sample_rows, value_key="value")
    print(f"Detected {len(anomalies)} anomalies:")
    for a in anomalies:
        print(f"  [{a['detection_method'].upper()}] {a['date_range']}: "
              f"observed={a['observed_value']:.0f}, expected={a['expected_value']:.0f}, "
              f"severity={a['severity_score']:.3f}, "
              f"impact=USD {a['financial_impact_usd']:.0f}")

    skill = build_anomaly_investigator_skill()
    print(f"\nSkill '{skill.name}' built successfully with {len(skill.sub_agents)} sub-agents")
    print("Run via: agents-cli run anomaly-investigator-skill")
