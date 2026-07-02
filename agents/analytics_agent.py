"""
agents/analytics_agent.py
========================
Ledger Sleuth — Analytics Agent

Pure Python statistical anomaly detector. Uses pandas, numpy, and scipy
to identify outliers and trend breaks with zero LLM/API calls.
"""

import os
import json
import logging
import sqlite3
import pandas as pd
import numpy as np
import scipy.stats as stats
from typing import Any, AsyncGenerator, Optional, Literal
from pydantic import BaseModel, Field
from google.adk.workflow._base_node import BaseNode
from google.adk import Event, Context

logger = logging.getLogger("ledger-sleuth.analytics-agent")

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


class PurePythonAnalytics:
    """
    Plain Python class that computes statistical anomalies on a pandas DataFrame
    using pandas, numpy, and scipy. Contains zero LLM or API calls.
    """
    def run(self, df: pd.DataFrame) -> dict:
        """
        Runs statistical computations on the given DataFrame.
        
        Returns:
            dict containing: outliers, trend_breaks, summary_stats, anomaly_count
        """
        if df.empty:
            return {
                "outliers": [],
                "trend_breaks": [],
                "summary_stats": {"mean": 0.0, "median": 0.0, "std": 0.0, "min": 0.0, "max": 0.0},
                "anomaly_count": 0
            }

        # 1. Identify target numeric column
        val_col = None
        for col in ["revenue", "value", "txn_count", "transaction_qty", "total_amount"]:
            if col in df.columns:
                val_col = col
                break
        if not val_col:
            # Fallback to first numeric column
            numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
            if numeric_cols:
                val_col = numeric_cols[0]

        if not val_col:
            return {
                "outliers": [],
                "trend_breaks": [],
                "summary_stats": {"mean": 0.0, "median": 0.0, "std": 0.0, "min": 0.0, "max": 0.0},
                "anomaly_count": 0
            }

        # Identify date column
        date_col = None
        for col in df.columns:
            if "date" in col.lower() or "time" in col.lower():
                date_col = col
                break

        # 2. Z-score outlier detection (flag anything beyond 2.5 std deviations)
        mean_val = df[val_col].mean()
        std_val = df[val_col].std()
        
        if pd.isna(std_val) or std_val == 0:
            z_scores = np.zeros(len(df))
        else:
            z_scores = (df[val_col] - mean_val) / std_val

        z_outliers_mask = np.abs(z_scores) > 2.5

        # 3. IQR-based outlier detection as a secondary check
        q1 = df[val_col].quantile(0.25)
        q3 = df[val_col].quantile(0.75)
        iqr = q3 - q1
        lower_bound = q1 - 1.5 * iqr
        upper_bound = q3 + 1.5 * iqr
        iqr_outliers_mask = (df[val_col] < lower_bound) | (df[val_col] > upper_bound)

        # 4. Outliers extraction
        outliers = []
        for idx in range(len(df)):
            is_z = z_outliers_mask.iloc[idx] if hasattr(z_outliers_mask, 'iloc') else z_outliers_mask[idx]
            is_iqr = iqr_outliers_mask.iloc[idx] if hasattr(iqr_outliers_mask, 'iloc') else iqr_outliers_mask[idx]
            
            if is_z or is_iqr:
                row_dict = df.iloc[idx].to_dict()
                # Ensure all serializable types
                for k, v in row_dict.items():
                    if isinstance(v, (pd.Timestamp, pd.Period)):
                        row_dict[k] = str(v)
                    elif pd.isna(v):
                        row_dict[k] = None
                        
                outliers.append({
                    "row_index": int(idx),
                    "data": row_dict,
                    "z_score": float(z_scores[idx]) if not pd.isna(z_scores[idx]) else 0.0,
                    "is_z_outlier": bool(is_z),
                    "is_iqr_outlier": bool(is_iqr),
                    "deviation_from_mean": float(row_dict[val_col] - mean_val)
                })

        # 5. Month-over-month percentage change (flag any swing greater than 20%)
        trend_breaks = []
        if date_col:
            try:
                df_temp = df.copy()
                df_temp['period_month'] = pd.to_datetime(df_temp[date_col]).dt.to_period('M')
                monthly = df_temp.groupby('period_month')[val_col].sum().reset_index()
                monthly = monthly.sort_values('period_month')
                monthly['pct_change'] = monthly[val_col].pct_change() * 100
                
                for idx, row in monthly.iterrows():
                    pct = row['pct_change']
                    if not pd.isna(pct) and abs(pct) > 20.0:
                        trend_breaks.append({
                            "month": str(row['period_month']),
                            "current_month_revenue": float(row[val_col]),
                            "pct_change": float(pct),
                            "swing_detected": True
                        })
            except Exception as e:
                logger.warning("MoM calculation failed: %s", e)

        # 6. Basic summary stats
        summary_stats = {
            "mean": float(mean_val) if not pd.isna(mean_val) else 0.0,
            "median": float(df[val_col].median()) if not pd.isna(df[val_col].median()) else 0.0,
            "std": float(std_val) if not pd.isna(std_val) else 0.0,
            "min": float(df[val_col].min()) if not pd.isna(df[val_col].min()) else 0.0,
            "max": float(df[val_col].max()) if not pd.isna(df[val_col].max()) else 0.0
        }

        return {
            "outliers": outliers,
            "trend_breaks": trend_breaks,
            "summary_stats": summary_stats,
            "anomaly_count": len(outliers) + len(trend_breaks)
        }


class AnalyticsAgent(BaseNode):
    name: str = "analytics_agent"
    description: str = "Pure Python statistical anomaly detector ADK wrapper"
    output_schema: Any = list[AnomalyItem]

    async def _run_impl(self, *, ctx: Context, node_input: Any) -> AsyncGenerator[Any, None]:
        """
        Interface for ADK workflow node.
        Reads SQL queries generated by SQL Agent, runs them via sqlite3,
        passes the combined DataFrame to PurePythonAnalytics.run(), and formats output for Investigator/UI.
        """
        # 1. Retrieve queries from session state
        sql_queries = ctx.state.get("sql_queries") or []
        from pydantic import BaseModel
        if isinstance(sql_queries, BaseModel):
            sql_queries = sql_queries.model_dump()
        if isinstance(sql_queries, str):
            try:
                sql_queries = json.loads(sql_queries)
            except json.JSONDecodeError:
                sql_queries = []
        if isinstance(sql_queries, dict):
            sql_queries = sql_queries.get("queries") or sql_queries.get("items") or []

        # Normalize items to dicts
        normalized_queries = []
        for q in sql_queries:
            if isinstance(q, BaseModel):
                normalized_queries.append(q.model_dump())
            elif isinstance(q, dict):
                normalized_queries.append(q)
            else:
                try:
                    normalized_queries.append(dict(q))
                except Exception:
                    pass
        sql_queries = normalized_queries
        logger.info("Normalized sql_queries: %s", sql_queries)
        db_path = os.environ.get("MCP_DB_PATH", "data/sales.db")

        # 1.5 Retrieve task plan and map step_id to filters
        task_plan = ctx.state.get("task_plan") or {}
        from pydantic import BaseModel as PydanticBaseModel
        if isinstance(task_plan, PydanticBaseModel):
            task_plan = task_plan.model_dump()
        if isinstance(task_plan, str):
            try:
                task_plan = json.loads(task_plan)
            except Exception:
                task_plan = {}
        
        steps_filters = {}
        if isinstance(task_plan, dict):
            steps = task_plan.get("steps") or []
            for step in steps:
                s_id = step.get("step_id")
                filters = step.get("filters") or {}
                if s_id is not None:
                    steps_filters[s_id] = filters

        # 2. Execute SQL queries using sqlite3 directly
        dfs = []
        def _flatten_params(params_input: Any) -> list:
            if not params_input:
                return []
            if isinstance(params_input, str):
                try:
                    import ast
                    parsed = ast.literal_eval(params_input)
                    if isinstance(parsed, (list, dict)):
                        params_input = parsed
                except Exception:
                    try:
                        params_input = json.loads(params_input)
                    except Exception:
                        if "," in params_input:
                            return [p.strip().strip("'\"") for p in params_input.split(",")]
                        return [params_input]

            flat = []
            def recurse(item):
                if isinstance(item, dict):
                    # Check if it has a 'value' or 'val' key representing the payload
                    val_keys = [k for k in item if str(k).lower().strip() in ("value", "val")]
                    if val_keys:
                        for vk in val_keys:
                            recurse(item[vk])
                    else:
                        _KNOWN_METADATA_KEYS = {
                            "store_id", "store_location", "date_from", "date_to",
                            "product_category", "product_type", "step_id", "description",
                            "sql", "params", "result_alias", "granularity", "action", "target_metric", "type"
                        }
                        for k, v in item.items():
                            if str(k).lower().strip() not in _KNOWN_METADATA_KEYS:
                                recurse(k)
                            recurse(v)
                elif isinstance(item, (list, tuple, set)):
                    for sub in item:
                        recurse(sub)
                elif item is not None and item != "":
                    flat.append(str(item))

            recurse(params_input)
            return flat

        dfs = []
        for q in sql_queries:
            sql = q.get("sql")
            params = _flatten_params(q.get("params"))
            
            # Resolve placeholders using step filters
            step_id = q.get("step_id")
            filters = steps_filters.get(step_id) or {}
            resolved_params = []
            for p in params:
                p_str = str(p).strip()
                if p_str.startswith("$") or (p_str.startswith("{") and p_str.endswith("}")):
                    key = p_str.strip("${}")
                    if key in filters and filters[key] is not None:
                        resolved_params.append(str(filters[key]))
                    elif key == "store_id" and "store_id" in filters:
                        resolved_params.append(str(filters["store_id"]))
                    elif key == "store_location" and "store_location" in filters:
                        resolved_params.append(str(filters["store_location"]))
                    elif key == "date_from" and "date_from" in filters:
                        resolved_params.append(str(filters["date_from"]))
                    elif key == "date_to" and "date_to" in filters:
                        resolved_params.append(str(filters["date_to"]))
                    else:
                        resolved_params.append(p)
                else:
                    resolved_params.append(p)
            params = resolved_params
            
            # Simple security validation checks
            from agents.sql_agent import validate_generated_queries
            try:
                validate_generated_queries([q])
            except Exception as e:
                logger.error("Query post-validation failed: %s", e)
                continue

            uri = f"file:{db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            try:
                df_q = pd.read_sql_query(sql, conn, params=params)
                dfs.append(df_q)
            except Exception as e:
                logger.error("Failed executing query via sqlite3: %s | Query: %s", e, sql)
            finally:
                conn.close()

        anomalies = []
        anomaly_id = 1
        pure_analytics = PurePythonAnalytics()

        for df_q in dfs:
            if df_q is None or df_q.empty:
                continue

            # Run analytics on this query's dataframe separately to avoid granularity dilution
            result_dict = pure_analytics.run(df_q)

            val_col = None
            for col in ["revenue", "value", "txn_count", "transaction_qty", "total_amount"]:
                if col in df_q.columns:
                    val_col = col
                    break
            if not val_col:
                numeric_cols = df_q.select_dtypes(include=[np.number]).columns.tolist()
                val_col = numeric_cols[0] if numeric_cols else "revenue"

            # Identify key columns
            date_col = None
            for col in df_q.columns:
                if "date" in col.lower() or "time" in col.lower():
                    date_col = col
                    break
            store_col = None
            for col in df_q.columns:
                if "store" in col.lower() or "location" in col.lower():
                    store_col = col
                    break

            median_val = result_dict["summary_stats"]["median"]

            # Map outliers
            for outlier in result_dict["outliers"]:
                row_data = outlier["data"]
                observed = row_data.get(val_col) or 0.0
                
                # Estimate deviation percent
                if median_val != 0:
                    deviation_pct = ((observed - median_val) / median_val) * 100
                else:
                    deviation_pct = 0.0
                    
                financial_impact = abs(observed - median_val)
                severity = min(1.0, abs(outlier["z_score"]) / 5.0) if outlier["is_z_outlier"] else 0.5
                
                detection_method = "z_score" if outlier["is_z_outlier"] else "zero_detection"
                if observed == 0:
                    detection_method = "zero_detection"
                    severity = 1.0

                anomalies.append({
                    "anomaly_id": anomaly_id,
                    "metric": val_col,
                    "store_location": row_data.get(store_col) or "Chain-wide",
                    "date_range": str(row_data.get(date_col) or ""),
                    "observed_value": round(observed, 2),
                    "expected_value": round(median_val, 2),
                    "deviation_pct": round(deviation_pct, 1),
                    "severity_score": round(severity, 3),
                    "detection_method": detection_method,
                    "financial_impact_usd": round(financial_impact, 2)
                })
                anomaly_id += 1

            # Map trend breaks
            for tb in result_dict["trend_breaks"]:
                observed = tb["current_month_revenue"]
                pct_change = tb["pct_change"]
                expected = observed / (1 + pct_change / 100) if (1 + pct_change / 100) != 0 else 0.0
                financial_impact = abs(observed - expected)
                severity = min(1.0, abs(pct_change) / 50.0)

                anomalies.append({
                    "anomaly_id": anomaly_id,
                    "metric": val_col,
                    "store_location": "Chain-wide",
                    "date_range": tb["month"],
                    "observed_value": round(observed, 2),
                    "expected_value": round(expected, 2),
                    "deviation_pct": round(pct_change, 1),
                    "severity_score": round(severity, 3),
                    "detection_method": "rolling_avg_break",
                    "financial_impact_usd": round(financial_impact, 2)
                })
                anomaly_id += 1

        # Deduplicate final anomalies list
        seen_anomalies = set()
        unique_anomalies = []
        for anomaly in anomalies:
            key = (
                anomaly["metric"],
                anomaly["store_location"],
                anomaly["date_range"],
                anomaly["observed_value"]
            )
            if key not in seen_anomalies:
                seen_anomalies.add(key)
                unique_anomalies.append(anomaly)
        anomalies = unique_anomalies

        # Cap to top 10 anomalies by severity so the Investigator context stays small
        anomalies.sort(key=lambda a: a["severity_score"], reverse=True)
        anomalies = anomalies[:10]

        # Save to state (this satisfies output_key="detected_anomalies")
        ctx.state["detected_anomalies"] = anomalies
        yield anomalies

# ── Singleton ─────────────────────────────────────────────────────────────────
analytics_agent = AnalyticsAgent()
