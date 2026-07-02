"""
app.py
======
Ledger Sleuth — Central Web Application Server

Wraps the Ledger Sleuth orchestrator into a lightweight FastAPI service.
Serves the premium static HTML/CSS/JS frontend dashboard.
Bundles sales.db SQLite read-only.
"""

import os
import sys
import logging
from dotenv import load_dotenv

# Load environment first before importing any local modules
dotenv_path = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(dotenv_path=dotenv_path, override=True)

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Ensure project root is in path
sys.path.insert(0, os.path.dirname(__file__))

from agents.orchestrator import LedgerSleuthAuditor, TransientModelError

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ledger-sleuth.webserver")

app = FastAPI(
    title="Ledger Sleuth API",
    description="Backend API supporting the multi-agent forensic auditor.",
    version="0.1.0"
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize Auditor singleton
try:
    auditor = LedgerSleuthAuditor()
except Exception as e:
    logger.error("Failed to initialize Auditor: %s", e)
    auditor = None

class AuditRequest(BaseModel):
    query: str

@app.get("/api/audit", status_code=405)
async def audit_get_not_allowed():
    """Explicitly reject GET requests to prevent static file fall-through 404s."""
    raise HTTPException(status_code=405, detail="Method Not Allowed. Use POST instead.")

@app.post("/api/audit")
async def run_audit(req: AuditRequest):
    """Execute audit query and return trace results."""
    if not auditor:
        raise HTTPException(
            status_code=500,
            detail="Database or Auditor not initialized. Make sure sales.db is seeded."
        )
    using_ollama = os.environ.get("LEDGER_MODEL", "").startswith("ollama/")
    if not using_ollama and not os.environ.get("GOOGLE_API_KEY"):
        raise HTTPException(
            status_code=400,
            detail="API Key missing: Please configure GOOGLE_API_KEY (not needed when using Ollama)."
        )
    try:
        results = await auditor.run_audit(req.query)
        return results
    except ValueError as e:
        # Caught prompt injection or query length exceptions
        raise HTTPException(status_code=400, detail=str(e))
    except TransientModelError as e:
        # Gemini backend overloaded — client should retry later
        logger.warning("Transient model error surfaced to client: %s", e)
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        logger.error("Audit runtime exception: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Audit execution failed: {str(e)}")

# Mount static frontend files
static_dir = os.path.join(os.path.dirname(__file__), "frontend", "demo_ui")
if os.path.exists(static_dir):
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
else:
    logger.warning("Static directory not found at: %s. Serving API only.", static_dir)
