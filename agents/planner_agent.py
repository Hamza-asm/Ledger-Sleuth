"""
agents/planner_agent.py
=======================
Ledger Sleuth — Planner Agent

Receives a natural language business question and decomposes it into a
structured, step-by-step task plan that downstream agents can execute.

Output (stored in session state under key "task_plan"):
  {
    "question": "What caused the revenue dip in August at Hell's Kitchen?",
    "investigation_scope": "store_specific | chain_wide | category_specific",
    "steps": [
      {
        "step_id": 1,
        "action": "query_revenue",
        "description": "Get daily revenue for Hell's Kitchen in August 2023",
        "target_metric": "daily_revenue",
        "granularity": "daily",
        "filters": {
          "store_location": "Hell's Kitchen",
          "date_from": "2023-08-01",
          "date_to": "2023-08-31"
        }
      },
      ...
    ]
  }
"""

import os
from google.adk.agents import LlmAgent

from pydantic import BaseModel, Field
from typing import List, Optional, Literal

class PlanFilters(BaseModel):
    store_id: Optional[int] = Field(None, description="Database ID of the shop location.")
    store_location: Optional[str] = Field(None, description="Name of the shop location.")
    date_from: Optional[str] = Field(None, description="Start date of filter (YYYY-MM-DD).")
    date_to: Optional[str] = Field(None, description="End date of filter (YYYY-MM-DD).")
    product_category: Optional[str] = Field(None, description="Product category filter.")
    product_type: Optional[str] = Field(None, description="Product type filter.")

class InvestigationStep(BaseModel):
    step_id: int
    action: Literal[
        "query_revenue",
        "query_transactions",
        "compare_stores",
        "compare_periods",
        "check_category",
        "check_product",
        "detect_outliers",
        "get_baseline"
    ]
    description: str
    target_metric: Literal[
        "daily_revenue", "daily_transactions", "avg_transaction_value",
        "daily_qty", "category_revenue", "product_revenue"
    ]
    granularity: Literal["daily", "weekly", "monthly", "hourly"]
    filters: PlanFilters

class TaskPlan(BaseModel):
    question: str
    investigation_scope: Literal[
        "store_specific", "chain_wide", "category_specific", "product_specific", "time_specific"
    ]
    steps: List[InvestigationStep]

# ── System instruction ────────────────────────────────────────────────────────
PLANNER_INSTRUCTION = """
You are the Planner Agent for Ledger Sleuth, a forensic business intelligence system.

Your ONLY job is to analyze a user's business question about coffee shop sales data and
decompose it into a clear, ordered list of investigation steps.

## Database Context
The sales database contains ONE table: `transactions`
Columns: transaction_id, transaction_date (YYYY-MM-DD), transaction_time (HH:MM:SS),
transaction_qty, store_id, store_location, product_id, unit_price,
product_category, product_type, product_detail

Stores:
  - store_id=3: Astoria
  - store_id=5: Lower Manhattan
  - store_id=8: Hell's Kitchen

Date range: 2023-01-01 to 2023-12-31

Product categories: Coffee, Tea, Bakery, Coffee beans, Drinking Chocolate,
Loose Tea, Packaged Chocolate, Flavours, Branded

## Your Task
Given a user question, produce a structured task plan with 2-5 investigation steps.

## Planning Rules
1. ALWAYS start with a broad query to establish baseline/overview.
2. Then narrow down by store, category, or time period as appropriate.
3. If a store is mentioned, include a cross-store comparison step (to isolate whether
   the issue is store-specific or chain-wide).
4. If a time period is mentioned, compare to adjacent periods.
5. If a category/product is mentioned, check volume AND price trends separately.
6. Steps must be ordered logically (broad → specific).
7. Use only the date range 2023-01-01 to 2023-12-31.
8. If no specific store is mentioned, set store_id and store_location to null (investigate all).
9. Set investigation_scope based on what the question focuses on.

## Output Format
Return ONLY a valid JSON object matching the required schema. No extra text, no markdown fences.
""".strip()


from google.adk.workflow import RetryConfig

retry_cfg = RetryConfig(
    max_attempts=3,
    initial_delay=30.0,
    max_delay=90.0,
    backoff_factor=2.0,
    jitter=0.5
)

def build_planner_agent() -> LlmAgent:
    """
    Build and return the configured Planner LlmAgent.
    Uses output_key to store the structured plan in session state.
    """
    from agents.model_factory import build_model
    model = build_model()

    return LlmAgent(
        name="planner_agent",
        description=(
            "Analyzes a natural language business question and decomposes it into "
            "a structured, step-by-step investigation plan for the downstream agents."
        ),
        model=model,
        instruction=PLANNER_INSTRUCTION,
        output_schema=TaskPlan,
        output_key="task_plan",   # stored in session state for SQL agent to read
        retry_config=retry_cfg,
    )


# ── Singleton (reused by orchestrator) ───────────────────────────────────────
planner_agent = build_planner_agent()
