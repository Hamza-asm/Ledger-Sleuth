// script.js
document.addEventListener("DOMContentLoaded", () => {
    // --- Elements ---
    const runBtn = document.getElementById("run-btn");
    const btnText = runBtn.querySelector(".btn-text");
    const loader = runBtn.querySelector(".loader");
    const queryInput = document.getElementById("query-input");
    const presetBtns = document.querySelectorAll(".preset-btn");
    const tabLinks = document.querySelectorAll(".tab-link");
    const tabPanes = document.querySelectorAll(".tab-pane");

    // Views
    const reportView = document.getElementById("report-view");
    const investigatorView = document.getElementById("investigator-view");
    const analyticsView = document.getElementById("analytics-view");
    const sqlView = document.getElementById("sql-view");
    const plannerView = document.getElementById("planner-view");

    // Stats
    const statCount = document.getElementById("stat-count");
    const statImpact = document.getElementById("stat-impact");
    const statDeviation = document.getElementById("stat-deviation");

    // --- Tab Management ---
    tabLinks.forEach(link => {
        link.addEventListener("click", () => {
            const targetTab = link.dataset.tab;

            tabLinks.forEach(l => l.classList.remove("active"));
            tabPanes.forEach(p => p.classList.remove("active"));

            link.classList.add("active");
            document.getElementById(`tab-${targetTab}`).classList.add("active");
        });
    });

    // --- Presets ---
    presetBtns.forEach(btn => {
        btn.addEventListener("click", () => {
            queryInput.value = btn.dataset.query;
            presetBtns.forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
        });
    });

    // --- Pipeline Simulation ---
    const pipelineSteps = [
        { id: "step-planner", text: "Planner Agent analyzing query..." },
        { id: "step-sql", text: "SQL Agent generating DB queries..." },
        { id: "step-analytics", text: "Analytics Agent computing outliers..." },
        { id: "step-investigator", text: "Investigator Agent building hypothesis..." },
        { id: "step-report", text: "Report Agent synthesizing findings..." }
    ];
    let simulationTimer = null;

    function resetPipeline() {
        document.querySelectorAll(".pipeline-step").forEach(el => {
            el.classList.remove("active", "completed");
        });
    }

    function startPipelineSimulation() {
        resetPipeline();
        let stepIdx = 0;
        
        const updateStep = () => {
            if (stepIdx > 0) {
                const prevStep = document.getElementById(pipelineSteps[stepIdx - 1].id);
                if (prevStep) {
                    prevStep.classList.remove("active");
                    prevStep.classList.add("completed");
                }
            }
            if (stepIdx < pipelineSteps.length) {
                const currentStep = document.getElementById(pipelineSteps[stepIdx].id);
                if (currentStep) {
                    currentStep.classList.add("active");
                }
                btnText.textContent = pipelineSteps[stepIdx].text;
                stepIdx++;
            }
        };

        updateStep(); // initial
        // The real backend takes about 1-2 minutes. We cycle steps every ~15 seconds to look realistic.
        simulationTimer = setInterval(updateStep, 15000);
    }

    function completePipeline() {
        if (simulationTimer) clearInterval(simulationTimer);
        document.querySelectorAll(".pipeline-step").forEach(el => {
            el.classList.remove("active");
            el.classList.add("completed");
        });
    }

    function failPipeline() {
        if (simulationTimer) clearInterval(simulationTimer);
        document.querySelectorAll(".pipeline-step").forEach(el => {
            el.classList.remove("active");
        });
    }

    // --- API / Execution ---
    runBtn.addEventListener("click", async () => {
        const query = queryInput.value.trim();
        if (!query) {
            alert("Please enter or select a query scenario first.");
            return;
        }

        // Set Loading State
        runBtn.disabled = true;
        loader.classList.remove("hidden");
        
        // Hide previous traces
        document.getElementById("trace-empty").style.display = "block";
        sqlView.innerHTML = "";
        plannerView.innerHTML = "";

        startPipelineSimulation();

        try {
            const response = await fetch("/api/audit", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ query })
            });

            if (!response.ok) {
                const errData = await response.json();
                throw new Error(errData.detail || "Server error executing audit.");
            }

            const data = await response.json();
            completePipeline();
            renderResults(data);
        } catch (error) {
            console.error(error);
            failPipeline();
            showErrorState(error.message);
        } finally {
            runBtn.disabled = false;
            btnText.textContent = "Execute Forensic Audit";
            loader.classList.add("hidden");
        }
    });

    function renderResults(data) {
        // 1. Render Markdown Report
        if (data.report) {
            reportView.innerHTML = parseMarkdown(data.report);
        } else {
            reportView.innerHTML = `<div class="empty-state"><h3>Failed to Generate Report</h3></div>`;
        }

        // 2. Render Investigator Findings
        // Backend can return: array of anomaly objects, a dict {tool_calls:[...]}, or a raw string
        const rawInv = data.investigated_anomalies;
        let invAnomalies = [];
        let invRawFallback = null;

        if (Array.isArray(rawInv) && rawInv.length > 0) {
            // Check if array items look like proper anomaly objects (have anomaly_id or root_cause_hypothesis)
            const firstItem = rawInv[0];
            if (firstItem && (firstItem.anomaly_id !== undefined || firstItem.root_cause_hypothesis !== undefined)) {
                invAnomalies = rawInv;
            } else {
                // Array of something else — show as raw JSON
                invRawFallback = rawInv;
            }
        } else if (rawInv && typeof rawInv === 'object') {
            // Dict shape (e.g. {tool_calls: [...]} from local model) — show as trace
            invRawFallback = rawInv;
        } else if (typeof rawInv === 'string' && rawInv.trim().length > 0) {
            invRawFallback = rawInv;
        }

        if (invAnomalies.length > 0) {
            investigatorView.innerHTML = invAnomalies.map(a => {
                const conf = (a.confidence || 'medium').toLowerCase();
                const confClass = `confidence-${conf}`;
                return `
                    <div class="investigation-card">
                        <h4>Anomaly #${a.anomaly_id} — ${a.store_location || 'Chain-wide'}</h4>
                        <div class="investigation-meta">
                            Metric: <b>${a.metric || '—'}</b> | Date: <b>${a.date_range || '—'}</b> | Deviation: <b>${a.deviation_pct || 0}%</b>
                        </div>
                        <p class="cause"><b>Root Cause Hypothesis:</b> ${a.root_cause_hypothesis || 'No hypothesis generated.'}</p>
                        <ul>
                            ${(a.evidence || []).map(e => `<li>${e}</li>`).join("")}
                        </ul>
                        <span class="confidence-indicator ${confClass}">Confidence: ${a.confidence || 'Medium'}</span>
                    </div>
                `;
            }).join("");
        } else if (invRawFallback !== null) {
            // Show the raw investigation output in a readable code block
            const rawText = typeof invRawFallback === 'string'
                ? invRawFallback
                : JSON.stringify(invRawFallback, null, 2);
            investigatorView.innerHTML = `
                <div class="code-trace-item">
                    <h4>Investigation Output <span style="font-size:0.75rem;color:var(--text-secondary);font-weight:400;">(raw model output — structured parsing not available for local models)</span></h4>
                    <pre><code>${escapeHtml(rawText)}</code></pre>
                </div>
            `;
        } else {
            investigatorView.innerHTML = `<div class="empty-state"><h3>No investigation details available.</h3></div>`;
        }

        // 3. Render Statistical Anomalies (Analytics Tab)
        const stats = data.detected_anomalies || [];
        if (stats.length > 0) {
            const totalImpact = stats.reduce((sum, s) => sum + (s.financial_impact_usd || 0), 0);
            const maxDeviation = Math.max(...stats.map(s => Math.abs(s.deviation_pct || 0)));

            statCount.textContent = stats.length;
            statImpact.textContent = `$${totalImpact.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
            statDeviation.textContent = `${maxDeviation.toFixed(1)}%`;

            analyticsView.innerHTML = `
                <table>
                    <thead>
                        <tr>
                            <th>ID</th>
                            <th>Store</th>
                            <th>Metric</th>
                            <th>Date / Period</th>
                            <th>Observed</th>
                            <th>Expected</th>
                            <th>Deviation</th>
                            <th>Severity</th>
                            <th>Method</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${stats.map(s => `
                            <tr>
                                <td><b>#${s.anomaly_id}</b></td>
                                <td>${s.store_location || 'Chain-wide'}</td>
                                <td>${s.metric}</td>
                                <td><code>${s.date_range}</code></td>
                                <td>$${(s.observed_value || 0).toLocaleString()}</td>
                                <td>$${(s.expected_value || 0).toLocaleString()}</td>
                                <td style="color: ${(s.deviation_pct || 0) < 0 ? 'var(--danger-color)' : 'var(--success-color)'}">
                                    <b>${(s.deviation_pct || 0) > 0 ? '+' : ''}${s.deviation_pct}%</b>
                                </td>
                                <td><code>${(s.severity_score || 0).toFixed(3)}</code></td>
                                <td><span class="confidence-indicator" style="background: rgba(255,255,255,0.03); color: var(--text-secondary); border: 1px solid var(--border-color); padding: 2px 6px;">${s.detection_method}</span></td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            `;
        } else {
            statCount.textContent = "-";
            statImpact.textContent = "-";
            statDeviation.textContent = "-";
            analyticsView.innerHTML = `<div class="empty-state"><h3>No statistical anomalies detected.</h3></div>`;
        }

        // 4. Render SQL and Planner Trace together
        const sqls = data.sql_queries || [];
        const plan = data.task_plan;
        const traceEmpty = document.getElementById("trace-empty");

        if (sqls.length > 0 || plan) {
            traceEmpty.style.display = "none";
        }

        if (plan) {
            plannerView.innerHTML = `
                <div class="code-trace-item">
                    <h4>Decomposed Execution Plan</h4>
                    <pre><code class="language-json">${escapeHtml(JSON.stringify(plan, null, 2))}</code></pre>
                </div>
            `;
        }

        if (sqls.length > 0) {
            sqlView.innerHTML = sqls.map(q => `
                <div class="code-trace-item">
                    <h4>Step ${q.step_id} — ${escapeHtml(q.description || '')}</h4>
                    <pre><code class="language-sql">${escapeHtml(q.sql || '')}</code></pre>
                    <div class="params">
                        <b>Parameters:</b> <code>${escapeHtml(JSON.stringify(q.params, null, 2))}</code>
                        &nbsp;|&nbsp; <b>Result Alias:</b> <code>${escapeHtml(q.result_alias || '')}</code>
                    </div>
                </div>
            `).join("");
        }
    }

    // HTML escape helper to prevent XSS and rendering glitches in <pre> blocks
    function escapeHtml(str) {
        if (typeof str !== 'string') str = String(str);
        return str
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function showErrorState(message) {
        reportView.innerHTML = `
            <div class="empty-state" style="color: var(--danger-color)">
                <i data-lucide="triangle-alert" class="empty-icon" style="opacity: 0.9"></i>
                <h3 style="color: var(--danger-color)">Execution Failed</h3>
                <p style="margin-top: 10px; max-width: 500px; color: var(--text-secondary)">${message}</p>
            </div>
        `;
        investigatorView.innerHTML = `<div class="empty-state"><h3>Investigation halted due to execution failure.</h3></div>`;
        analyticsView.innerHTML = `<div class="empty-state"><h3>Analytics unavailable.</h3></div>`;
        
        const traceEmpty = document.getElementById("trace-empty");
        if (traceEmpty) {
            traceEmpty.innerHTML = `<i data-lucide="triangle-alert" class="empty-icon"></i><h3>Execution halted.</h3>`;
            traceEmpty.style.display = "block";
        }
        
        if (typeof lucide !== 'undefined') lucide.createIcons();
        sqlView.innerHTML = "";
        plannerView.innerHTML = "";

        statCount.textContent = "-";
        statImpact.textContent = "-";
        statDeviation.textContent = "-";
    }

    // --- Simple Markdown Parser (Converts MD to safe HTML) ---
    function parseMarkdown(md) {
        // Fix bad LLM list formatting (asterisks on the same line)
        md = md.replace(/(\.|\w|:)\s+\*(?=\s)/g, "$1\n*");
        
        // Use marked.js if available
        if (typeof marked !== 'undefined') {
            return marked.parse(md);
        }

        let html = md;
        // Block headers
        html = html.replace(/^#\s+(.*?)$/gm, "<h1>$1</h1>");
        html = html.replace(/^##\s+(.*?)$/gm, "<h2>$1</h2>");
        html = html.replace(/^###\s+(.*?)$/gm, "<h3>$1</h3>");
        
        // Lists
        html = html.replace(/^\*\s+(.*?)$/gm, "<li>$1</li>");
        html = html.replace(/^-\s+(.*?)$/gm, "<li>$1</li>");
        // Wrap contiguous <li> tags in <ul>
        // This is a naive regex but works fine for generated reports
        html = html.replace(/(<li>.*?<\/li>)+/gs, match => `<ul>${match}</ul>`);

        // Bold / code formatting
        html = html.replace(/\*\*(.*?)\*\*/g, "<b>$1</b>");
        html = html.replace(/`(.*?)`/g, "<code>$1</code>");

        // Parse tables
        const lines = html.split("\n");
        let inTable = false;
        let tableRows = [];
        let output = [];

        for (let i = 0; i < lines.length; i++) {
            let line = lines[i].trim();
            if (line.startsWith("|")) {
                inTable = true;
                // Parse row cells
                const cells = line.split("|").slice(1, -1).map(c => c.trim());
                tableRows.push(cells);
            } else {
                if (inTable) {
                    // Generate table HTML
                    output.push(buildHtmlTable(tableRows));
                    tableRows = [];
                    inTable = false;
                }
                output.push(line);
            }
        }
        if (inTable) {
            output.push(buildHtmlTable(tableRows));
        }

        return output.join("\n<br>\n");
    }

    function buildHtmlTable(rows) {
        if (rows.length === 0) return "";
        // Header is row 0. Row 1 is the alignment dashes |---|
        const headers = rows[0];
        const dataRows = rows.slice(2);

        let tableHtml = "<table><thead><tr>";
        headers.forEach(h => tableHtml += `<th>${h}</th>`);
        tableHtml += "</tr></thead><tbody>";

        dataRows.forEach(row => {
            tableHtml += "<tr>";
            row.forEach(c => tableHtml += `<td>${c}</td>`);
            tableHtml += "</tr>";
        });

        tableHtml += "</tbody></table>";
        return tableHtml;
    }
});
