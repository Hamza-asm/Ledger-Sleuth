"""
agents/orchestrator.py
======================
Ledger Sleuth — Central Orchestrator

Planner -> SQL -> Analytics -> Investigator -> Report

Features:
  - Async runner with clean cancellation (no orphan threads).
  - Whole-audit retry with backoff for transient model errors (503/429).
  - Parses Investigator JSON text output into structured data.
"""

import os
import re
import sys
import json
import asyncio
import logging
from typing import Any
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


# ── Errors ────────────────────────────────────────────────────────────────────

class TransientModelError(RuntimeError):
    """Raised when the LLM backend is temporarily unavailable (503/429)."""


# Substrings that identify a temporary, retryable model failure
_TRANSIENT_MARKERS = (
    "503",
    "UNAVAILABLE",
    "429",
    "RESOURCE_EXHAUSTED",
    "high demand",
    "overloaded",
    "quota",
    "MALFORMED_FUNCTION_CALL",  # usually transient — a retry typically succeeds
)

# Retry policy for the whole audit
_MAX_AUDIT_ATTEMPTS = 3
_RETRY_DELAYS_SECONDS = [20, 45]  # delay before attempt 2, attempt 3


def _is_transient(error_code: Any, error_message: Any) -> bool:
    blob = f"{error_code} {error_message}"
    return any(marker.lower() in blob.lower() for marker in _TRANSIENT_MARKERS)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _coerce_json(value: Any) -> Any:
    """
    Best-effort conversion of an LLM text output into structured JSON.
    Resilient to markdown fences, leading/trailing prose, and formatting.
    """
    if value is None or isinstance(value, (list, dict)):
        return value
    if isinstance(value, str):
        text = value.strip()
        
        # 1. Try extracting content inside markdown code blocks
        code_block_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
        if code_block_match:
            try:
                return json.loads(code_block_match.group(1).strip())
            except json.JSONDecodeError:
                pass
                
        # 2. Try parsing the direct string
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 3. Locate bracket-enclosed boundaries (resilient to leading/trailing prose)
        first_bracket = None
        for i, char in enumerate(text):
            if char in ("[", "{"):
                first_bracket = (char, i)
                break
        
        if first_bracket:
            bracket_type, start_idx = first_bracket
            opposite = "]" if bracket_type == "[" else "}"
            end_idx = text.rfind(opposite)
            if end_idx != -1 and end_idx > start_idx:
                try:
                    return json.loads(text[start_idx:end_idx + 1])
                except json.JSONDecodeError:
                    pass

        logger.warning("Could not parse LLM output as JSON; returning raw text.")
        return value
    return value


# ── ADK Workflow Definition ───────────────────────────────────────────────────

def build_ledger_sleuth_workflow() -> Workflow:
    """Compile the 5-agent graph workflow."""
    from google.adk.workflow import RetryConfig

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

    async def _run_workflow_once(self, sanitized_query: str) -> str:
        """
        Run the full workflow in a fresh session.
        Returns the session id on success.
        Raises TransientModelError for retryable failures, RuntimeError otherwise.
        """
        from google.genai import types

        session = await self.session_service.create_session(
            app_name="ledger_sleuth",
            user_id="user_default"
        )
        run_config = RunConfig(max_llm_calls=40)

        msg = types.Content(
            role="user",
            parts=[types.Part.from_text(text=sanitized_query)]
        )

        events = self.runner.run_async(
            user_id="user_default",
            session_id=session.id,
            new_message=msg,
            run_config=run_config,
        )

        run_error = None
        try:
            async for event in events:
                error_code = getattr(event, "error_code", None)
                if error_code:
                    err_msg = getattr(event, "error_message", None) or "Unknown execution error."
                    logger.error("Runner execution failed with code %s: %s", error_code, err_msg)
                    if _is_transient(error_code, err_msg):
                        run_error = TransientModelError(
                            f"Transient model failure [{error_code}]: {err_msg}"
                        )
                    else:
                        run_error = RuntimeError(
                            f"Auditor Node Failed [{error_code}]: {err_msg}"
                        )
                    break
        finally:
            # Close the generator so ADK cancels any in-flight node tasks.
            await events.aclose()

        if run_error is not None:
            raise run_error

        return session.id

    async def run_audit(self, query: str) -> dict:
        """Run a forensic audit query with retry on transient model errors."""
        # 1. Security check user input
        sanitized_query = sanitize_user_input(query)
        logger.info("Starting audit workflow for query: '%s'", sanitized_query)

        # 2. Execute workflow with whole-audit retry for 503/429/etc.
        session_id = None
        last_transient: TransientModelError | None = None

        for attempt in range(1, _MAX_AUDIT_ATTEMPTS + 1):
            try:
                session_id = await self._run_workflow_once(sanitized_query)
                last_transient = None
                break
            except TransientModelError as e:
                last_transient = e
                if attempt < _MAX_AUDIT_ATTEMPTS:
                    delay = _RETRY_DELAYS_SECONDS[attempt - 1]
                    logger.warning(
                        "Attempt %d/%d hit a transient model error. Retrying in %ds. (%s)",
                        attempt, _MAX_AUDIT_ATTEMPTS, delay, e,
                    )
                    await asyncio.sleep(delay)

        if last_transient is not None:
            raise TransientModelError(
                "The AI model is temporarily overloaded (all retries exhausted). "
                "Please try again in a minute, or switch LEDGER_MODEL in .env "
                "(e.g. gemini-2.0-flash). "
                f"Last error: {last_transient}"
            )

        # 3. Fetch the final committed session state
        session = await self.session_service.get_session(
            app_name="ledger_sleuth",
            user_id="user_default",
            session_id=session_id,
        )
        state = session.state

        # 4. Security post-check on generated SQL
        from pydantic import BaseModel
        raw_queries = state.get("sql_queries")
        if isinstance(raw_queries, BaseModel):
            raw_queries = raw_queries.model_dump()
        sql_queries = _coerce_json(raw_queries)
        if isinstance(sql_queries, dict):
            sql_queries = sql_queries.get("queries") or sql_queries.get("items") or []
        
        normalized_queries = []
        for q in sql_queries:
            if isinstance(q, BaseModel):
                normalized_queries.append(q.model_dump())
            elif isinstance(q, dict):
                normalized_queries.append(q)
        sql_queries = normalized_queries

        if sql_queries:
            validate_generated_queries(sql_queries)

        # 5. Parse investigator output (plain JSON text -> list of dicts)
        investigated_anomalies = _coerce_json(state.get("investigated_anomalies"))

        report = state.get("report")
        task_plan = _coerce_json(state.get("task_plan"))
        detected_anomalies = state.get("detected_anomalies")

        logger.info("Audit workflow completed. Report generated: %s", report is not None)
        if detected_anomalies:
            logger.info("Stats: %s", redact_for_log(detected_anomalies))

        return {
            "report": report,
            "task_plan": task_plan,
            "sql_queries": sql_queries,
            "detected_anomalies": detected_anomalies,
            "investigated_anomalies": investigated_anomalies,
            "session_id": session_id,
        }


# ── Standalone / CLI Entrypoint ───────────────────────────────────────────────

def main():
    """CLI wrapper for running audits."""
    if len(sys.argv) < 2:
        print("Usage: python agents/orchestrator.py '<audit_question>'")
        print("Example: python agents/orchestrator.py 'What caused the Hell Kitchen drop in August?'")
        sys.exit(1)

    query = sys.argv[1]

    if not os.environ.get("GOOGLE_API_KEY"):
        print("Error: GOOGLE_API_KEY environment variable is not set.")
        print("Create a .env file containing: GOOGLE_API_KEY=your_key")
        sys.exit(1)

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
