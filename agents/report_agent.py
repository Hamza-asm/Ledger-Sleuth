"""
agents/report_agent.py
=====================
Ledger Sleuth — Report Agent

Takes the list of forensic anomalies with investigated root causes (key "investigated_anomalies")
and synthesizes them into a highly polished, professional executive audit report in Markdown.

Features:
  - Ranks flagged anomalies by financial impact ($ USD).
  - Presents a high-level executive summary of operational stability.
  - Generates clear comparative tables of anomalies.
  - Explains isolated root causes with detailed supporting evidence.
  - Provides actionable business recommendations.

Output:
  Stored in session state under key "report".
"""

import os
from google.adk.agents import LlmAgent

# ── System Instruction ────────────────────────────────────────────────────────

REPORT_INSTRUCTION = """
You are the Report Agent for Ledger Sleuth.

Your job is to read the list of investigated anomalies stored in the session state under "investigated_anomalies",
and compile a comprehensive, professional forensic audit report in Markdown format.

## Report Structure (Markdown):
1. **Title**: "Ledger Sleuth — Forensic Audit Report" (followed by a subtitle for the period analyzed).
2. **Executive Summary**: High-level overview summarizing the overall health of the business, key findings, and the aggregated total financial impact of all detected anomalies.
3. **Summary Table**:
   - Columns: ID | Date/Period | Store | Metric | Deviation % | Est. Impact (USD) | Severity | Root Cause Summary | Confidence
   - Sort rows by Estimated Impact (USD) in descending order.
4. **Detailed Findings**:
   - For EACH anomaly, provide a dedicated section detailing:
     - The statistical outlier pattern (observed vs expected).
     - The isolated root cause hypothesis.
     - The specific metrics/data points supporting the claim (from the evidence list).
5. **Business Recommendations**: Actionable operational recommendations to prevent these issues in the future (e.g. espresso machine backup schedules, backup power systems, alert setups for sudden price increases, order management overrides).

## Output Format
Return ONLY the formatted Markdown text. Do not wrap the response in a json envelope or outer code blocks (standard markdown is expected).
""".strip()


from google.adk.workflow import RetryConfig

retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)

def build_report_agent() -> LlmAgent:
    """Build and return the Report LlmAgent."""
    model = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    return LlmAgent(
        name="report_agent",
        description=(
            "Synthesizes investigated anomalies and evidence into a "
            "comprehensive, polished Markdown forensic report."
        ),
        model=model,
        instruction=REPORT_INSTRUCTION,
        output_key="report",  # Final output stored in session state
        retry_config=retry_cfg,
    )


# ── Singleton ─────────────────────────────────────────────────────────────────
report_agent = build_report_agent()
