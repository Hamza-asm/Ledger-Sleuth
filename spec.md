# Ledger Sleuth — Project Specification

## 1. Overview

**Track:** Agents for Business
**Core concept:** A multi-agent system that investigates business sales data like a forensic auditor — not just generating dashboards, but actively detecting anomalies, building root-cause hypotheses, and reporting quantified financial impact.

**Dataset:** Kaggle "Coffee Shop Sales" dataset (public, free, equally accessible — compliant with Section 2.6.a of competition rules). Converted to a local SQLite database (`sales.db`).

---

## 2. Agent Workflow

Five agents, orchestrated as an ADK 2.0 graph workflow.

| Agent | Role | Input | Output |
|---|---|---|---|
| **Planner Agent** | Parses the user's natural language question, decomposes it into an execution plan | User query (e.g. "What caused the revenue dip in March?") | Step-by-step task plan |
| **SQL Agent** | Translates the plan into SQL queries against the known schema | Task plan + DB schema | Validated SQL query |
| **MCP Execution Tool** | Executes the SQL safely against `sales.db`, returns raw rows | SQL query | Raw result set |
| **Analytics Agent** | Runs statistical anomaly detection (outliers, trend breaks, unexpected variance) on the result set | Raw data | List of flagged anomalies with severity scores |
| **Investigator Agent** | Cross-references flagged anomalies against other tables/time windows to build a root-cause hypothesis | Flagged anomalies + DB access (via MCP) | Anomaly + evidence + hypothesis |
| **Report Agent** | Synthesizes everything into an executive summary, ranked by financial impact | Investigated anomalies | Markdown report (tables/summary) |

**Orchestration:** A top-level Planner-led ADK graph routes between nodes; Investigator Agent loops back to MCP tool calls as needed before handing off to Report Agent.

---

## 3. Tech Stack

- **Agent framework:** Google ADK 2.0 (graph-based workflow API)
- **Tooling/CLI:** `agents-cli` (scaffold, install, lint, playground, eval, deploy)
- **IDE:** Antigravity (agentic IDE, drives scaffolding and code generation via prompts)
- **LLM:** Gemini (via AI Studio free-tier API key, or Vertex AI if using `gcloud` ADC)
- **Database:** SQLite (`sales.db`) — bundled read-only inside the Cloud Run container image. Since the dataset is static (no live writes during operation), each container instance ships with its own copy of the seeded DB, avoiding the persistence/concurrency issues SQLite would normally have on stateless Cloud Run instances. No external DB licensing or hosting cost.
- **MCP layer:**
  - Custom `business-data-mcp` server exposing tools: `query_sales`, `get_anomaly_baseline`, `get_table_schema`
  - Optionally backed by **MCP Toolbox for Databases** (Google Cloud) if a managed/hosted DB connection is preferred over raw SQLite access — decouples the agent from direct DB driver code and is a clean way to demonstrate "Google Cloud MCP" integration without committing to a fully cloud-hosted DB
  - ADK docs MCP server (`adk-docs-mcp` via `mcpdoc`) — dev-time only, helps Antigravity reference live ADK documentation while generating code (not part of the shipped product)
- **Backend:** Python (FastAPI optional, if exposing a REST layer beyond `agents-cli playground`)
- **Frontend:** Streamlit (for development/testing) → lightweight custom HTML/Tailwind interface for the final demo, visually showing the agent reasoning chain (Planner → SQL → Anomaly → Investigation → Report) rather than just a chat box
- **Deployment:** Cloud Run (via `agents-cli` deploy pipeline)
- **Security/CI:** Semgrep pre-commit hooks (block hardcoded secrets), `.env` for credentials

---

## 4. Security Features

- **Secrets management:** All API keys/DB credentials in `.env`, excluded via `.gitignore`. No hardcoded keys anywhere in committed code.
- **Pre-commit scanning:** Semgrep hook blocks commits containing hardcoded API keys or credentials; Antigravity auto-remediates flagged issues before re-attempting commit.
- **SQL injection / prompt injection defense:** SQL Agent validates and sanitizes generated queries before execution (parameterized queries only, no raw string concatenation); user input is checked for injection-style instructions before being passed to any agent.
- **PII masking:** If the dataset contains any identifiable fields (customer IDs, staff names), mask or pseudonymize before passing to the LLM or writing to logs (e.g. "Employee #4521" instead of a real name).
- **Least-privilege MCP tools:** MCP server tools are read-only against `sales.db` — no write/delete operations exposed to agents.
- **Logging hygiene:** No raw query results or PII written to persistent logs; only structured, redacted summaries.

---

## 5. Project Structure

```
ledger-sleuth/
├── agents/
│   ├── planner_agent.py
│   ├── sql_agent.py
│   ├── analytics_agent.py
│   ├── investigator_agent.py
│   └── report_agent.py
├── tools/
│   └── mcp_server/
│       ├── server.py            # business-data-mcp server
│       └── mcp.json             # MCP server config
├── data/
│   ├── raw/                     # original Kaggle CSV
│   └── sales.db                 # SQLite database
├── frontend/
│   ├── streamlit_app.py         # dev/test UI
│   └── demo_ui/                 # final HTML/Tailwind demo interface
├── .agents/
│   └── skills/
│       └── anomaly-investigator-skill/   # packaged reusable Skill
├── tests/
│   └── test_agents.py
├── Dockerfile                   # bundles sales.db read-only into the image
├── .env.example
├── .gitignore
├── pyproject.toml
├── agents-cli-manifest.yaml
└── README.md
```

---

## 6. Open Items / Next Steps

1. Finalize anomaly types to plant/verify in the Coffee Shop Sales dataset so the demo reliably finds something on camera.
2. Confirm whether MCP Toolbox (Google Cloud) is used or a fully custom lightweight MCP server is sufficient (custom is faster to build given 7-day window).
3. Write Day 2 prompt: MCP server + SQLite schema setup.
