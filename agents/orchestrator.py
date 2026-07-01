"""
agents/orchestrator.py
======================
Ledger Sleuth — Central Orchestrator

Wires the five specialist agents together into an ADK 2.0 Graph Workflow:
  Planner -> SQL -> Analytics -> Investigator -> Report

Features:
  - Validates and sanitizes user input (prompt injection protection).
  - Configures the central session runner.
  - Exposes a simple program entry point for running audits.
"""

import os
import sys
import json
import logging
from dotenv import load_dotenv

from google.adk import Workflow, Runner
from google.adk.sessions import InMemorySessionService
from google.adk.agents import RunConfig

# Load environment configs
dotenv_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
load_dotenv(dotenv_path=dotenv_path, override=True)

# Setup logging
logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("ledger-sleuth.orchestrator")

# Import agents and security checks
from agents.security import sanitize_user_input, redact_for_log
from agents.planner_agent import planner_agent
from agents.sql_agent import sql_agent, validate_generated_queries
from agents.analytics_agent import analytics_agent
from agents.investigator_agent import investigator_agent
from agents.report_agent import report_agent


# ── ADK Workflow Definition ───────────────────────────────────────────────────

def build_ledger_sleuth_workflow() -> Workflow:
    """
    Compile the 5-agent graph workflow.
    Executes in sequence:
      1. Planner: parses query → task_plan
      2. SQL: task_plan → sql_queries
      3. Analytics: sql_queries → executing SQL via MCP → statistical anomaly filtering → detected_anomalies
      4. Investigator: detected_anomalies → forensic cross-reference SQL via MCP → investigated_anomalies
      5. Report: investigated_anomalies → Markdown audit generation → report
    """
    from google.adk.workflow import RetryConfig

    # Built-in retry handler: automatically backs off when hitting Gemini rate limits (429s)
    retry_cfg = RetryConfig(
        max_attempts=3,
        initial_delay=30.0,
        max_delay=90.0,
        backoff_factor=2.0,
        jitter=0.5
    )

    return Workflow(
        name="ledger_sleuth_workflow",
        description="A multi-agent forensic auditor workflow for sales data.",
        retry_config=retry_cfg,
        edges=[
            ("START", planner_agent),
            (planner_agent, sql_agent),
            (sql_agent, analytics_agent),
            (analytics_agent, investigator_agent),
            (investigator_agent, report_agent),
        ]
    )


# ── Central Runner wrapper ────────────────────────────────────────────────────

class LedgerSleuthAuditor:
    """High-level wrapper to load configs, validate inputs, and run audits."""

    def __init__(self):
        self.workflow = build_ledger_sleuth_workflow()
        self.session_service = InMemorySessionService()
        self.runner = Runner(
            app=None,
            app_name="ledger_sleuth",
            agent=self.workflow,
            session_service=self.session_service,
        )

    async def run_audit(self, query: str) -> dict:
        """
        Run a forensic audit query.

        Args:
            query: Natural language question from the user.

        Returns:
            Dict containing the final markdown report and intermediate agent outputs.
        """
        # 1. Security check user input
        sanitized_query = sanitize_user_input(query)
        logger.info("Starting audit workflow for query: '%s'", sanitized_query)

        # 2. Execute ADK workflow runner
        from google.genai import types

        session = await self.runner.session_service.create_session(
            app_name="ledger_sleuth",
            user_id="user_default"
        )
        run_config = RunConfig(max_llm_calls=25)

        # Construct types.Content payload
        msg = types.Content(
            role="user",
            parts=[types.Part.from_text(text=sanitized_query)]
        )

        # Run the workflow with correct parameters (new_message, session_id, user_id)
        events = self.runner.run(
            user_id="user_default",
            session_id=session.id,
            new_message=msg,
            run_config=run_config,
        )

        # Pull events generator to completion
        for event in events:
            # Check for execution errors yielded from the runner's background thread
            if hasattr(event, "error_code") and event.error_code:
                err_msg = getattr(event, "error_message", "Unknown execution error.")
                logger.error("Runner execution failed with code %s: %s", event.error_code, err_msg)
                raise RuntimeError(
                    f"Auditor Node Failed [{event.error_code}]: {err_msg}"
                )

        # Retrieve the final session state values
        state = session.state
        
        # Security post-check: Validate LLM generated queries if present in state
        sql_queries = state.get("sql_queries")
        if sql_queries:
            validate_generated_queries(sql_queries)

        report = state.get("report")
        task_plan = state.get("task_plan")
        detected_anomalies = state.get("detected_anomalies")
        investigated_anomalies = state.get("investigated_anomalies")

        logger.info("Audit workflow completed. Report generated: %s", report is not None)
        if detected_anomalies:
            logger.info("Stats: %s", redact_for_log(detected_anomalies))

        return {
            "report": report,
            "task_plan": task_plan,
            "sql_queries": sql_queries,
            "detected_anomalies": detected_anomalies,
            "investigated_anomalies": investigated_anomalies,
            "session_id": session.id,
        }


# ── Standalone / CLI CLI Entrypoint ───────────────────────────────────────────

def main():
    """CLI wrapper for running audits."""
    if len(sys.argv) < 2:
        print("Usage: python agents/orchestrator.py '<audit_question>'")
        print("Example: python agents/orchestrator.py 'What caused the Hell Kitchen drop in August?'")
        sys.exit(1)

    query = sys.argv[1]
    
    # Check for API key
    if not os.environ.get("GOOGLE_API_KEY"):
        print("Error: GOOGLE_API_KEY environment variable is not set.")
        print("Create a .env file containing: GOOGLE_API_KEY=your_key")
        sys.exit(1)

    import asyncio
    auditor = LedgerSleuthAuditor()
    try:
        results = asyncio.run(auditor.run_audit(query))
        print("\n" + "="*80)
        print("LEDGER SLEUTH AUDIT REPORT")
        print("="*80)
        print(results.get("report") or "No report was generated.")
        print("="*80)
    except Exception as e:
        print(f"\nError running audit: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
