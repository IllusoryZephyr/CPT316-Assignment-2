# Node-RED Dashboard 2.0 Hub (`node-red/`)

This folder contains the Event-Driven / Flow-Based JavaScript UI and orchestration layer for the **Food Redistribution & Expiry Rule Engine**.

## Setup & Installation

1. Install **Node.js (LTS)** and **Node-RED**:
   ```bash
   npm install -g --unsafe-perm node-red
   ```
2. Install **Dashboard 2.0** (`@flowfuse/node-red-dashboard`) either via **Manage Palette** in the Node-RED editor (`http://localhost:1880`) or in your `~/.node-red` user directory:
   ```bash
   npm install @flowfuse/node-red-dashboard
   ```
3. Start Node-RED:
   ```bash
   node-red
   ```
4. Open the Node-RED editor at `http://localhost:1880`, click **Menu (☰) → Import → select a file to import**, and choose `node-red/flows.json`.
5. Click **Deploy**, then open the live Dashboard 2.0 UI at:
   `http://localhost:1880/dashboard`

## Included Flows

1. **Flow 1 — Food Batch Entry:**
   - The form collects the batch details, donor, halal status and allergens. The optional **Sealed packaging** and **Contamination reported** checkboxes default to off. Reported contamination always triggers `DISCARD`. Sealed packaging prevents composting if the batch fails the expiry or temperature check.
   - JavaScript `function` node validates inputs (rejects blank names, `weight_kg <= 0`, or invalid category) and normalizes comma-separated allergens into a lowercase JSON array.
   - Sends `POST http://localhost:8000/api/batches`, displays an immediate toast + decision card, and triggers a dashboard refresh.
2. **Flow 2 — Live Inventory & Status Updates:**
   - Queries `GET http://localhost:8000/api/batches` to populate the Dashboard Table.
   - Provides **Mark Collected** (`PATCH /api/batches/{id}/status`) and **Re-evaluate** (`POST /api/batches/{id}/re-evaluate`) actions.
3. **Flow 3 — Event-Driven Expiry Watcher & Alerts:**
   - Periodic `inject` (every 60s) polls `GET /api/batches/expiring?hours=4`.
   - **Simulate 1 Hour Passed** button triggers `POST /api/simulate-time` (`{"hours": 1.0}`).
   - `switch` + `function` nodes route `priority === "HIGH"` alerts to the Urgent Alert Banner and Toast Notification (plus a debug/optional Telegram hook).
4. **Flow 4 — Waste Summary Charts:**
   - Queries `GET /api/summary` and updates the Doughnut (kg by action) and Bar (count by action) charts plus KPI totals.
