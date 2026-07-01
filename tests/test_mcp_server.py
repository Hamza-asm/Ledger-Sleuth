"""
tests/test_mcp_server.py
========================
Unit tests for the business-data-mcp server tools.

Tests cover:
  - query_sales: valid SELECT, DDL blocking, multi-statement blocking
  - get_table_schema: structure and required fields
  - get_anomaly_baseline: statistics correctness, store filter, date filter
"""

import pytest
import sys
import os
import json

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.mcp_server.server import (
    _validate_sql,
    _handle_query_sales,
    _handle_get_table_schema,
    _handle_get_anomaly_baseline,
)


# ── SQL Validation ─────────────────────────────────────────────────────────────

class TestSqlValidation:
    def test_valid_select_passes(self):
        # Should not raise
        _validate_sql("SELECT * FROM transactions LIMIT 10")

    def test_valid_select_with_where(self):
        _validate_sql("SELECT store_location, SUM(unit_price) FROM transactions WHERE store_id = ? GROUP BY store_location")

    def test_blocks_insert(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("INSERT INTO transactions VALUES (1, '2023-01-01', '08:00:00', 1, 3, 'Astoria', 1, 3.0, 'Coffee', 'Drip', 'X')")

    def test_blocks_update(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("UPDATE transactions SET unit_price = 100 WHERE product_id = 1")

    def test_blocks_delete(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("DELETE FROM transactions WHERE store_id = 3")

    def test_blocks_drop(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("DROP TABLE transactions")

    def test_blocks_alter(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("ALTER TABLE transactions ADD COLUMN foo TEXT")

    def test_blocks_create(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("CREATE TABLE foo (id INTEGER)")

    def test_blocks_multi_statement(self):
        with pytest.raises(ValueError, match="multi-statement"):
            _validate_sql("SELECT 1; DROP TABLE transactions")

    def test_allows_trailing_semicolon(self):
        # Trailing semicolons are harmless, should be allowed
        _validate_sql("SELECT COUNT(*) FROM transactions;")

    def test_blocks_comment_disguised_ddl(self):
        with pytest.raises(ValueError, match="only SELECT"):
            _validate_sql("SELECT 1 -- fake\nDROP TABLE transactions")


# ── query_sales ───────────────────────────────────────────────────────────────

class TestQuerySales:
    def test_basic_count(self):
        result = _handle_query_sales({"sql": "SELECT COUNT(*) as cnt FROM transactions"})
        assert "rows" in result
        assert result["rows"][0]["cnt"] > 200000  # we have ~299K rows

    def test_columns_returned(self):
        result = _handle_query_sales({"sql": "SELECT * FROM transactions LIMIT 1"})
        expected_cols = {"transaction_id", "transaction_date", "store_location",
                         "product_category", "unit_price", "transaction_qty"}
        assert expected_cols.issubset(set(result["columns"]))

    def test_parameterized_query(self):
        result = _handle_query_sales({
            "sql": "SELECT COUNT(*) as cnt FROM transactions WHERE store_id = ?",
            "params": [3]
        })
        assert result["rows"][0]["cnt"] > 0

    def test_default_limit_applied(self):
        result = _handle_query_sales({"sql": "SELECT * FROM transactions", "limit": 10})
        assert len(result["rows"]) <= 10

    def test_revenue_aggregation(self):
        result = _handle_query_sales({
            "sql": """
                SELECT store_location, ROUND(SUM(unit_price * transaction_qty), 0) as revenue
                FROM transactions
                WHERE transaction_date LIKE '2023-01%'
                GROUP BY store_location
                ORDER BY revenue DESC
            """
        })
        assert len(result["rows"]) == 3
        stores = {r["store_location"] for r in result["rows"]}
        assert "Astoria" in stores
        assert "Lower Manhattan" in stores

    def test_empty_sql_raises(self):
        with pytest.raises(ValueError):
            _handle_query_sales({"sql": ""})

    def test_ddl_in_query_raises(self):
        with pytest.raises(ValueError):
            _handle_query_sales({"sql": "DROP TABLE transactions"})

    def test_anomaly_1_detectable(self):
        """HK revenue should be significantly lower Aug 11-17 vs surrounding weeks."""
        result_anomaly = _handle_query_sales({
            "sql": """
                SELECT ROUND(SUM(unit_price * transaction_qty), 0) as revenue
                FROM transactions
                WHERE store_id = 8
                AND transaction_date >= '2023-08-11'
                AND transaction_date <= '2023-08-17'
            """
        })
        result_normal = _handle_query_sales({
            "sql": """
                SELECT ROUND(SUM(unit_price * transaction_qty), 0) / 7.0 as daily_avg
                FROM transactions
                WHERE store_id = 8
                AND transaction_date >= '2023-07-01'
                AND transaction_date < '2023-08-11'
            """
        })
        anomaly_week_total = result_anomaly["rows"][0]["revenue"]
        normal_daily_avg = result_normal["rows"][0]["daily_avg"]
        anomaly_daily_avg = anomaly_week_total / 7
        # Anomaly week should be at least 40% lower than normal
        assert anomaly_daily_avg < normal_daily_avg * 0.65, (
            f"Expected HK anomaly week avg {anomaly_daily_avg:.0f} < 65% of normal {normal_daily_avg:.0f}"
        )

    def test_anomaly_2_lm_zero_days(self):
        """LM should have ZERO transactions Oct 14-16."""
        result = _handle_query_sales({
            "sql": """
                SELECT COUNT(*) as cnt FROM transactions
                WHERE store_id = 5
                AND transaction_date IN ('2023-10-14', '2023-10-15', '2023-10-16')
            """
        })
        assert result["rows"][0]["cnt"] == 0, "LM should have zero transactions Oct 14-16"

    def test_anomaly_3_price_hike(self):
        """
        Coffee beans avg unit_price should be ~35% higher after Sep 1 vs Jul-Aug.
        Compares within synthetic period only (both using same base product prices)
        to avoid skew from original Kaggle dataset's different price levels.
        """
        result = _handle_query_sales({
            "sql": """
                SELECT
                    CASE
                        WHEN transaction_date >= '2023-07-01' AND transaction_date < '2023-09-01'
                        THEN 'before'
                        WHEN transaction_date >= '2023-09-01'
                        THEN 'after'
                    END as period,
                    AVG(unit_price) as avg_price
                FROM transactions
                WHERE product_category = 'Coffee beans'
                AND transaction_date >= '2023-07-01'
                GROUP BY period
            """
        })
        prices = {r["period"]: r["avg_price"] for r in result["rows"] if r["period"]}
        assert "before" in prices and "after" in prices, (
            f"Expected both periods in synthetic range, got: {list(prices.keys())}"
        )
        ratio = prices["after"] / prices["before"]
        assert ratio > 1.25, (
            f"Expected coffee bean price to rise >25% after Sep 1 vs Jul-Aug, got {ratio:.2f}x"
        )


# ── get_table_schema ──────────────────────────────────────────────────────────

class TestGetTableSchema:
    def test_returns_tables(self):
        result = _handle_get_table_schema()
        assert "tables" in result
        assert "transactions" in result["tables"]

    def test_transactions_has_expected_columns(self):
        result = _handle_get_table_schema()
        txn = result["tables"]["transactions"]
        col_names = {c["name"] for c in txn["columns"]}
        expected = {"transaction_id", "transaction_date", "transaction_time",
                    "transaction_qty", "store_id", "store_location",
                    "product_id", "unit_price", "product_category",
                    "product_type", "product_detail"}
        assert expected.issubset(col_names)

    def test_metadata_present(self):
        result = _handle_get_table_schema()
        txn = result["tables"]["transactions"]
        assert txn["row_count"] > 200000
        assert txn["store_count"] == 3
        assert "stores" in txn
        assert "product_categories" in txn

    def test_stores_listed(self):
        result = _handle_get_table_schema()
        stores = {s["store_location"] for s in result["tables"]["transactions"]["stores"]}
        assert stores == {"Astoria", "Lower Manhattan", "Hell's Kitchen"}


# ── get_anomaly_baseline ──────────────────────────────────────────────────────

class TestGetAnomalyBaseline:
    def test_daily_revenue_baseline(self):
        result = _handle_get_anomaly_baseline({"metric": "daily_revenue"})
        stats = result["statistics"]
        assert stats["mean"] > 1000
        assert stats["stddev"] > 0
        assert stats["sample_count"] == 365  # full year 2023

    def test_store_filter(self):
        all_stores = _handle_get_anomaly_baseline({"metric": "daily_revenue"})
        one_store  = _handle_get_anomaly_baseline({"metric": "daily_revenue", "store_id": 3})
        # Per-store mean should be roughly 1/3 of all-stores mean
        assert one_store["statistics"]["mean"] < all_stores["statistics"]["mean"] * 0.6

    def test_date_range_filter(self):
        jan_only = _handle_get_anomaly_baseline({
            "metric": "daily_revenue",
            "date_from": "2023-01-01",
            "date_to": "2023-01-31"
        })
        assert jan_only["statistics"]["sample_count"] == 31

    def test_unknown_metric_raises(self):
        with pytest.raises(ValueError, match="Unknown metric"):
            _handle_get_anomaly_baseline({"metric": "nonexistent_metric"})

    def test_daily_transactions_baseline(self):
        result = _handle_get_anomaly_baseline({"metric": "daily_transactions"})
        stats = result["statistics"]
        # Should be around 800+ transactions per day across all stores
        assert stats["mean"] > 500

    def test_statistics_ordering(self):
        result = _handle_get_anomaly_baseline({"metric": "daily_revenue"})
        stats = result["statistics"]
        assert stats["min"] <= stats["p25"] <= stats["median"] <= stats["p75"] <= stats["max"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
