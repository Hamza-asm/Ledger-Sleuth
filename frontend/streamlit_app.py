"""
frontend/streamlit_app.py
========================
Ledger Sleuth — Developer and Test UI

Provides an interactive dashboard for running and debugging forensic audits.
Displays the full multi-agent trace panel:
  Planner Plan → SQL Queries → Analytics Outliers → Investigator Causes → Report
"""

import os
import sys
import streamlit as st
import plotly.express as px
import pandas as pd
from dotenv import load_dotenv

# Ensure project root is in python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agents.orchestrator import LedgerSleuthAuditor

# Page Config
st.set_page_config(
    page_title="Ledger Sleuth — Forensic Audit Terminal",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Stylized Title
st.markdown("""
<div style="background-color:#1e293b;padding:20px;border-radius:10px;margin-bottom:25px;border:1px solid #334155">
    <h1 style="color:#f8fafc;margin:0;font-family:'Outfit',sans-serif;">🕵️‍♂️ Ledger Sleuth</h1>
    <p style="color:#94a3b8;margin:5px 0 0 0;font-size:1.1rem;">Multi-Agent Forensic Sales Auditor</p>
</div>
""", unsafe_allow_markup=True)

# sidebar configurations
st.sidebar.header("Configuration")
model_choice = st.sidebar.selectbox("LLM Model", ["gemini-2.0-flash", "gemini-1.5-pro"])
os.environ["LEDGER_MODEL"] = model_choice

# Presets
st.sidebar.subheader("Forensic Scenarios")
preset_queries = {
    "Equipment Failure (Aug)": "Investigate the Hell's Kitchen revenue dip in August 2023.",
    "Power Outage (Oct)": "Isolate the Lower Manhattan transaction anomalies in October 2023.",
    "Bean Price Hike (Sep)": "Audit the Coffee beans price increase and its effect on quantities sold chain-wide after September 1.",
    "Bakery Bulk Orders": "Check for late night high-quantity transactions in the Bakery category.",
    "Holiday Gift Surge": "Analyze the sales surge in Packaged Chocolate and Coffee Beans during late November."
}

selected_preset = st.sidebar.radio("Run Preset Audit", list(preset_queries.keys()), index=None)
query_input = st.text_input(
    "Enter Audit Question",
    value=preset_queries[selected_preset] if selected_preset else "",
    placeholder="e.g. What caused the sales drop at Hell's Kitchen in August?"
)

run_button = st.button("Run Forensic Audit", type="primary")

# Initialize Auditor
@st.cache_resource
def get_auditor():
    return LedgerSleuthAuditor()

try:
    auditor = get_auditor()
except Exception as e:
    st.error(f"Failed to initialize auditor: {e}")
    st.info("Make sure data/sales.db has been seeded: `python data/ingest.py`")
    st.stop()

if run_button and query_input:
    # Check for API Key
    if not os.environ.get("GOOGLE_API_KEY"):
        st.warning("Please set the GOOGLE_API_KEY environment variable in your .env file.")
        st.stop()

    with st.spinner("🕵️‍♂️ Ledger Sleuth agents are auditing database records..."):
        try:
            results = auditor.run_audit(query_input)
            
            # --- MAIN TABBED INTERFACE ---
            tab_report, tab_investigator, tab_analytics, tab_sql, tab_planner = st.tabs([
                "📄 Executive Report",
                "🔍 Forensic Investigation",
                "📊 Anomaly Analytics",
                "💾 SQL Query Trace",
                "🗺️ Task Planner"
            ])

            # 1. Report Tab
            with tab_report:
                st.subheader("Forensic Audit Report")
                if results.get("report"):
                    st.markdown(results["report"])
                else:
                    st.warning("No report generated.")

            # 2. Investigator Tab
            with tab_investigator:
                st.subheader("Root Cause Analysis")
                inv_anomalies = results.get("investigated_anomalies") or []
                if inv_anomalies:
                    for i, a in enumerate(inv_anomalies):
                        conf_color = "green" if a['confidence'] == 'high' else ("orange" if a['confidence'] == 'medium' else "red")
                        st.markdown(f"""
                        <div style="background-color:#1e293b;padding:15px;border-radius:8px;margin-bottom:15px;border:1px solid #334155">
                            <h4 style="margin:0;color:#f8fafc;">Anomaly #{a['anomaly_id']} — {a.get('store_location', 'Chain-wide')}</h4>
                            <p style="margin:5px 0;color:#94a3b8;"><b>Metric:</b> {a['metric']} | <b>Date:</b> {a['date_range']} | <b>Deviation:</b> {a['deviation_pct']}%</p>
                            <p style="margin:5px 0;color:#f8fafc;"><b>Root Cause Hypothesis:</b> {a['root_cause_hypothesis']}</p>
                            <p style="margin:5px 0;color:#f8fafc;"><b>Evidence:</b></p>
                            <ul style="margin:0;color:#94a3b8;">
                                {"".join(f"<li>{e}</li>" for e in a['evidence'])}
                            </ul>
                            <p style="margin:10px 0 0 0;color:{conf_color};font-weight:bold;">Confidence: {a['confidence'].upper()}</p>
                        </div>
                        """, unsafe_allow_markup=True)
                else:
                    st.info("No anomalies investigated.")

            # 3. Analytics Tab
            with tab_analytics:
                st.subheader("Statistical Outlier Detections")
                detected = results.get("detected_anomalies") or []
                if detected:
                    df = pd.DataFrame(detected)
                    st.dataframe(df, use_container_width=True)
                    
                    # Graph
                    st.subheader("Financial Impact Analysis")
                    fig = px.bar(
                        df,
                        x="date_range",
                        y="financial_impact_usd",
                        color="severity_score",
                        hover_data=["store_location", "deviation_pct"],
                        labels={"date_range": "Date", "financial_impact_usd": "Est. Impact (USD)"},
                        title="Anomalies Ranked by Severity and Estimated Impact"
                    )
                    st.plotly_chart(fig, use_container_width=True)
                else:
                    st.info("No anomalies detected by statistical algorithms.")

            # 4. SQL Trace Tab
            with tab_sql:
                st.subheader("Generated Parameterized Queries")
                sql_queries = results.get("sql_queries") or []
                if sql_queries:
                    for q in sql_queries:
                        st.markdown(f"**Step {q['step_id']} — {q['description']}**")
                        st.code(q["sql"], language="sql")
                        st.write("Parameters:", q["params"])
                        st.write("Result Alias:", q["result_alias"])
                        st.divider()
                else:
                    st.info("No queries generated.")

            # 5. Planner Tab
            with tab_planner:
                st.subheader("Decomposed Task Plan")
                plan = results.get("task_plan")
                if plan:
                    st.write(f"**Scope:** {plan.get('investigation_scope')}")
                    st.json(plan)
                else:
                    st.info("No task plan generated.")

        except Exception as e:
            st.error(f"Error during audit execution: {e}")
            st.exception(e)
