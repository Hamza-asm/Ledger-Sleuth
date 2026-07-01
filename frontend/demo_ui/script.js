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

    // --- API / Execution ---
    runBtn.addEventListener("click", async () => {
        const query = queryInput.value.trim();
        if (!query) {
            alert("Please enter or select a query scenario first.");
            return;
        }

        // Set Loading State
        runBtn.disabled = true;
        btnText.textContent = "Analyzing Ledger Records...";
        loader.classList.remove("hidden");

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
            renderResults(data);
        } catch (error) {
            console.error(error);
            showErrorState(error.message);
        } finally {
            runBtn.disabled = false;
            btnText.textContent = "Execute Forensic Audit";
            loader.classList.add("hidden");
        }
    });

    // --- Renderer ---
    function renderResults(data) {
        // 1. Render Markdown Report
        if (data.report) {
            reportView.innerHTML = parseMarkdown(data.report);
        } else {
            reportView.innerHTML = `<div class="empty-state"><h3>Failed to Generate Report</h3></div>`;
        }

        // 2. Render Investigator Findings
        const invAnomalies = data.investigated_anomalies || [];
        if (invAnomalies.length > 0) {
            investigatorView.innerHTML = invAnomalies.map(a => {
                const confClass = `confidence-${a.confidence.toLowerCase()}`;
                return `
                    <div class="investigation-card">
                        <h4>Anomaly #${a.anomaly_id} — ${a.store_location || 'Chain-wide'}</h4>
                        <div class="investigation-meta">
                            Metric: <b>${a.metric}</b> | Date: <b>${a.date_range}</b> | Deviation: <b>${a.deviation_pct}%</b>
                        </div>
                        <p class="cause"><b>Root Cause Hypothesis:</b> ${a.root_cause_hypothesis}</p>
                        <ul>
                            ${(a.evidence || []).map(e => `<li>${e}</li>`).join("")}
                        </ul>
                        <span class="confidence-indicator ${confClass}">Confidence: ${a.confidence}</span>
                    </div>
                `;
            }).join("");
        } else {
            investigatorView.innerHTML = `<div class="empty-state"><h3>No investigation details available.</h3></div>`;
        }

        // 3. Render Statistical Anomalies (Analytics Tab)
        const stats = data.detected_anomalies || [];
        if (stats.length > 0) {
            // Aggregate values
            const totalImpact = stats.reduce((sum, s) => sum + s.financial_impact_usd, 0);
            const maxDeviation = Math.max(...stats.map(s => Math.abs(s.deviation_pct)));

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
                                <td>$${s.observed_value.toLocaleString()}</td>
                                <td>$${s.expected_value.toLocaleString()}</td>
                                <td style="color: ${s.deviation_pct < 0 ? 'var(--danger-color)' : 'var(--success-color)'}">
                                    <b>${s.deviation_pct > 0 ? '+' : ''}${s.deviation_pct}%</b>
                                </td>
                                <td><code>${s.severity_score.toFixed(3)}</code></td>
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

        // 4. Render SQL Trace
        const sqls = data.sql_queries || [];
        if (sqls.length > 0) {
            sqlView.innerHTML = sqls.map(q => `
                <div class="code-trace-item">
                    <h4>Step ${q.step_id} — ${q.description}</h4>
                    <pre><code class="language-sql">${q.sql}</code></pre>
                    <div class="params">
                        Parameters: <code>${JSON.stringify(q.params)}</code> | Result Alias: <b>${q.result_alias}</b>
                    </div>
                </div>
            `).join("");
        } else {
            sqlView.innerHTML = `<div class="empty-state"><h3>No queries trace.</h3></div>`;
        }

        // 5. Render Planner Plan
        const plan = data.task_plan;
        if (plan) {
            plannerView.innerHTML = `
                <div class="code-trace-item">
                    <h4>Decomposed Execution Plan</h4>
                    <pre><code class="language-json">${JSON.stringify(plan, null, 2)}</code></pre>
                </div>
            `;
        } else {
            plannerView.innerHTML = `<div class="empty-state"><h3>No planner layout.</h3></div>`;
        }
    }

    function showErrorState(message) {
        reportView.innerHTML = `
            <div class="empty-state" style="color: var(--danger-color)">
                <span class="empty-icon" style="opacity: 0.9">⚠️</span>
                <h3 style="color: var(--danger-color)">Execution Failed</h3>
                <p style="margin-top: 10px; max-width: 500px; color: var(--text-secondary)">${message}</p>
            </div>
        `;
        investigatorView.innerHTML = `<div class="empty-state"><h3>Investigation halted due to execution failure.</h3></div>`;
        analyticsView.innerHTML = `<div class="empty-state"><h3>Analytics unavailable.</h3></div>`;
        sqlView.innerHTML = `<div class="empty-state"><h3>SQL generation halted.</h3></div>`;
        plannerView.innerHTML = `<div class="empty-state"><h3>Task planner halted.</h3></div>`;

        statCount.textContent = "-";
        statImpact.textContent = "-";
        statDeviation.textContent = "-";
    }

    // --- Simple Markdown Parser (Converts MD to safe HTML) ---
    function parseMarkdown(md) {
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

        return output.join("\n");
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
            tableHtml += "tr";
            tableHtml += "<tr>";
            row.forEach(c => tableHtml += `<td>${c}</td>`);
            tableHtml += "</tr>";
        });

        tableHtml += "</tbody></table>";
        return tableHtml;
    }
});
