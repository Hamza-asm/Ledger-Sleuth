<div align="center">
  <!-- TODO: Add your project thumbnail image below -->
  <img src="placeholder_image.png" alt="Ledger Sleuth Thumbnail" width="100%" style="border-radius: 8px;">
  <br><br>

  <h1>🕵️‍♂️ Ledger Sleuth</h1>
  <p><b>Multi-Agent Forensic Audit System for Business Sales Data</b></p>
  
  [![Google ADK 2.0](https://img.shields.io/badge/Google_ADK-2.0-blue.svg?logo=google)](https://github.com/google/agent-development-kit)
  [![Gemini 2.5 Flash](https://img.shields.io/badge/LLM-Gemini_2.5_Flash-8A2BE2.svg?logo=google-gemini)](https://ai.google.dev/)
  [![MCP Ready](https://img.shields.io/badge/Protocol-MCP-orange.svg)]()
  [![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB.svg?logo=python&logoColor=white)]()
  [![Cloud Run](https://img.shields.io/badge/Deployed_on-Cloud_Run-4285F4.svg?logo=google-cloud&logoColor=white)]()

</div>

---

## 🏆 Kaggle Capstone Project: Agents for Business Track
This project was developed for **Kaggle's AI Agents: Intensive Vibe Coding Capstone Project**. It demonstrates a real-world, enterprise-grade multi-agent architecture built to solve complex business financial analysis problems using the tools, SDKs, and techniques (Google ADK, MCP, Gemini) taught during the course.

## 🚨 The Problem
Traditional business intelligence dashboards are static. When a company experiences a sudden 15% dip in revenue or an anomalous spike in returns, a dashboard can only show *what* happened, not *why* it happened. Human analysts must then spend hours running SQL queries, cross-referencing tables, and hunting for root causes. This manual forensic auditing is slow, expensive, and prone to missing subtle correlations.

## 💡 The Solution
**Ledger Sleuth** is an active, autonomous multi-agent system that investigates business sales data like a forensic auditor. 
Instead of just displaying a chart, you can ask Ledger Sleuth natural language questions (e.g., *"Why did revenue drop in March?"*). The system automatically writes SQL, detects statistical anomalies, hypothesizes root causes, and generates an executive summary outlining the financial impact—entirely autonomously.

---

## 🧠 Agent Architecture
Ledger Sleuth relies on a specialized **5-Agent Graph Workflow** orchestrated by Google's ADK (Agent Development Kit). Each agent is narrowly scoped for maximum accuracy:

1. **Planner Agent:** Parses user queries and decomposes them into a step-by-step JSON execution plan.
2. **SQL Agent:** Analyzes the database schema and writes deterministic, sanitized SQL queries based on the plan.
3. **Analytics Agent:** Executes the SQL via an **MCP (Model Context Protocol)** tool, reads the raw data, and flags statistical anomalies (outliers, trend breaks).
4. **Investigator Agent:** Takes the flagged anomalies and cross-references them against other tables (looping back to the MCP tool) to build a root-cause hypothesis.
5. **Report Agent:** Synthesizes the findings into a clean, executive markdown report ranked by financial impact.

```mermaid
graph TD
    User([User Query]) --> Planner
    Planner --> SQL[SQL Agent]
    SQL --> MCP[(MCP Tool: SQLite)]
    MCP --> Analytics[Analytics Agent]
    Analytics --> Investigator[Investigator Agent]
    Investigator -. loops queries .-> MCP
    Investigator --> Report[Report Agent]
    Report --> Final([Executive Report])
```

---

## 🛠 Tech Stack
* **Agent Framework:** Google ADK 2.0 (Graph-based orchestration)
* **LLM:** Gemini 2.5 Flash (via Vertex AI)
* **Tools Protocol:** Model Context Protocol (MCP) for secure database access
* **Database:** SQLite (Bundled read-only containerized DB)
* **Frontend:** Custom HTML/Vanilla JS with Tailwind CSS aesthetics
* **Backend:** FastAPI
* **Deployment:** Google Cloud Run (Continuous Deployment via GitHub)

---

## 🔒 Security & Best Practices
Ledger Sleuth implements enterprise security patterns:
* **No Hardcoded Secrets:** All API keys are loaded via `.env` and injected securely via Google Cloud Secret Manager.
* **Read-Only Database Tool:** The MCP server strictly limits the agents to `SELECT` queries, preventing accidental data destruction.
* **SQL Injection Defense:** The SQL Agent parameterizes queries, and the architecture restricts direct user input to the database layer.

---

## 💻 Local Setup Guide

### 1. Prerequisites
- Python 3.11+
- Git

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/Hamza-asm/Ledger-Sleuth.git
cd Ledger-Sleuth

# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -e .
```

### 3. Environment Configuration
Create a `.env` file in the root directory and add your API keys:
```ini
GOOGLE_API_KEY=your_google_api_key_here
LEDGER_MODEL=vertex/gemini-2.5-flash
GOOGLE_CLOUD_PROJECT=your_project_id
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_GENAI_USE_VERTEXAI=true
MCP_DB_PATH=data/sales.db
```

### 4. Run the Application Locally
```bash
# Start the FastAPI backend and web server
uvicorn app:app --host 127.0.0.1 --port 8080
```
Open `http://localhost:8080` in your browser to interact with the Ledger Sleuth dashboard!

---

## ☁️ Deployment (Google Cloud Run)
Ledger Sleuth is fully containerized and configured for Google Cloud Run.

### Manual CLI Deployment
```bash
# Ensure gcloud is authenticated and project is set
gcloud run deploy ledger-sleuth \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --set-secrets="GOOGLE_API_KEY=GOOGLE_API_KEY:latest" \
  --set-env-vars="LEDGER_MODEL=vertex/gemini-2.5-flash,GOOGLE_CLOUD_PROJECT=your_project_id"
```

### Continuous Deployment via GitHub
1. Navigate to **Cloud Run** in the Google Cloud Console.
2. Select the `ledger-sleuth` service and click **Set up continuous deployment**.
3. Link this GitHub repository, select the `main` branch, and set the build type to `Dockerfile` (`/Dockerfile`).
4. Any `git push` will now automatically build and deploy the latest version!

---

<div align="center">
  <p><i>Developed with Antigravity IDE and Google ADK for the Kaggle Capstone.</i></p>
</div>
