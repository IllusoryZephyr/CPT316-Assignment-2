# Food Redistribution & Expiry Rule Engine (CPT316 Assignment 2)

A multi-paradigm campus surplus-food redistribution platform built with **3 programming languages** and **3 paradigms**:

1. **JavaScript (Event-Driven / Flow-Based)** — Node-RED + Dashboard 2.0 (`@flowfuse/node-red-dashboard`) on port `1880`
2. **Python (Object-Oriented)** — FastAPI + OOP `FoodBatch` hierarchy + SQLite on port `8000`
3. **Prolog (Logic / Declarative)** — SWI-Prolog HTTP/JSON rule engine (`thread_httpd` + `http_json`) on port `8080`

---

## System Architecture

```text
+-----------------------------------+      HTTP/JSON      +------------------------------------+      HTTP/JSON      +----------------------------------+
|  Node-RED + Dashboard 2.0 (1880)  | ------------------> |  Python FastAPI + OOP + SQLite     | ------------------> |  SWI-Prolog Rule Engine (8080)   |
|  JS Event-Driven / Flow-Based     |  POST /api/batches  |  (8000)                            |  POST /evaluate     |  Declarative Logic & Backtracking|
|  - Log Surplus Food Form          |  GET  /api/batches  |  - FoodBatch ABC & Subclasses      |                     |  - Safety & Danger-Zone Rules    |
|  - Live Inventory Table           |  POST /simulate-time|  - Polymorphic risk_score()        |  <------------------ |  - Halal/Cold/Allergen Matching  |
|  - Expiry Alerts & Summary Charts | <------------------ |  - SQLite Audit & Batch Logging    |   DONATE/DISCOUNT/  |  - Human-Readable Explanations   |
+-----------------------------------+                     +------------------------------------+   COMPOST/DISCARD   +----------------------------------+
```

---

## Repository Structure

```text
├── contract.md                     # Locked JSON payloads, ports, SQLite schema, error codes
├── README.md                       # 1-minute startup guide and demo walkthrough
├── prolog-engine/                  # Member 2: Logic / Declarative Prolog
│   ├── recipients.pl               # Charity/compost facts & safety thresholds
│   ├── rules.pl                    # unsafe_food/3, compostable/1, eligible_recipient/6, decide_action/6 and /7
│   ├── server.pl                   # HTTP/JSON server on port 8080
│   ├── tests.pl                    # plunit rule tests
│   └── server_tests.pl             # /evaluate contract validation tests
├── python-backend/                 # Member 3: Object-Oriented Python + SQLite
│   ├── requirements.txt
│   ├── models.py                   # FoodBatch ABC, subclasses, Recipient, DecisionRecord, Pydantic
│   ├── database.py                 # SQLite DatabaseManager
│   ├── services.py                 # RuleEngineClient (httpx) + FoodManagementService
│   ├── main.py                     # FastAPI REST endpoints on port 8000
│   └── seed.py                     # Seeds 10 realistic demo food batches
├── node-red/                       # Member 1: Event-Driven JS + Dashboard 2.0
│   ├── flows.json                  # Batch entry, inventory, alerts, charts and recipient management
│   ├── package.json
│   └── README.md
└── tests/                          # Member 4: Integration & QA
    ├── test_backend_regressions.py # Database and service regression tests
    ├── test_e2e.py                 # 12 scenarios with a live Prolog server
    └── postman_collection.json     # Postman v2.1 collection
```

---

## Prerequisites

- **SWI-Prolog** 9.x / 11.x (`swipl` on PATH)
- **Python** 3.11+ (`pip install -r python-backend/requirements.txt`)
- **Node.js (LTS)** + **Node-RED** + `@flowfuse/node-red-dashboard`

On Windows, open a new terminal after installing SWI-Prolog and run `swipl --version`.
The startup script also checks the Scoop installation in your user profile.
To create the Python environment used by `start.ps1`, run these commands once from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r python-backend\requirements.txt
```

---

## Quick Start (1 Command on Windows)

Start all three services (SWI-Prolog `:8080`, FastAPI `:8000`, Node-RED `:1880`) in the background with one command:
```powershell
.\start.ps1
```
Optional flag:
- `.\start.ps1 -Seed` replaces existing batches and decision history with 10 demo batches.

Stop all three services with one command:
```powershell
.\stop.ps1
```
*(If PowerShell blocks `.ps1` scripts, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)*

---

## 1-Minute Manual Startup Guide (3 Terminals)

Start the three services in order:

**Terminal 1 — SWI-Prolog Rule Server (Port `8080`):**
```bash
swipl prolog-engine/server.pl
```

**Terminal 2 — Python FastAPI Backend (Port `8000`):**
```bash
uvicorn main:app --app-dir python-backend --port 8000
```

**Terminal 3 — Node-RED Dashboard 2.0 (Port `1880`):**
```bash
node-red
```
Then open:
- **Node-RED Editor:** `http://localhost:1880` (import `node-red/flows.json` and click **Deploy**)
- **Live Dashboard UI:** `http://localhost:1880/dashboard`
- **FastAPI Swagger Docs:** `http://localhost:8000/docs`

### Reset & Seed Demo Data

Before your live presentation (while SWI-Prolog is running):
```bash
python python-backend/seed.py
```

---

## Member 2 · How matching works

The Prolog engine applies the project's example thresholds in [recipients.pl](prolog-engine/recipients.pl).
Reported contamination always leads to `DISCARD`. If a batch fails the expiry or temperature check,
the engine looks for a compost facility with enough space. Unsafe sealed or packaged items and
items with no suitable compost site go to `DISCARD`.

For an urgent batch that passes those checks, `eligible_recipient/6` uses `member/2` to try
charities in database order. A failed constraint causes Prolog to try the next candidate.
For example, the food bank blocks peanuts, so the Nasi Lemak example in [contract.md](contract.md)
goes to Penang Soup Kitchen if it has space. If no charity qualifies, the batch gets a medium-priority
discount. Longer-lived batches get a low-priority discount.

The constraints are separate from the search through recipients. Adding a charity requires a database
row, and changing a temperature threshold requires one fact. The first eligible match wins, so the
order of recipients can affect how often each receives food. The thresholds are for coursework only.

## Running automated tests

From the repository root in PowerShell, run the Prolog and Python suites without starting any services.

```powershell
swipl -l prolog-engine/tests.pl -l prolog-engine/server_tests.pl -g run_tests -t halt
.\.venv\Scripts\python.exe -m pytest -q tests/test_backend_regressions.py
```

For integration testing, start `swipl prolog-engine/server.pl` in one terminal. Run the following in a
second terminal. It uses the real rule server, an in-process FastAPI app and a temporary SQLite database.

```powershell
.\.venv\Scripts\python.exe tests/test_e2e.py --isolated
```

Omitting `--isolated` tests the running FastAPI server on port 8000. This mode writes records and
advances simulated time. Use a fresh test database because existing assignments consume capacity.
