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
│   ├── rules.pl                    # unsafe_food/3, compostable/1, eligible_recipient/5, decide_action/5
│   ├── server.pl                   # HTTP/JSON server on port 8080
│   └── tests.pl                    # plunit test suite (11 test cases)
├── python-backend/                 # Member 3: Object-Oriented Python + SQLite
│   ├── requirements.txt
│   ├── models.py                   # FoodBatch ABC, subclasses, Recipient, DecisionRecord, Pydantic
│   ├── database.py                 # SQLite DatabaseManager
│   ├── services.py                 # RuleEngineClient (httpx) + FoodManagementService
│   ├── main.py                     # FastAPI REST endpoints on port 8000
│   └── seed.py                     # Seeds 10 realistic demo food batches
├── node-red/                       # Member 1: Event-Driven JS + Dashboard 2.0
│   ├── flows.json                  # 4 flows + 3-tab Dashboard 2.0 UI
│   ├── package.json
│   └── README.md
└── tests/                          # Member 4: Integration & QA
    ├── test_e2e.py                 # Automated 8-scenario end-to-end test suite
    └── postman_collection.json     # Postman v2.1 collection
```

---

## Prerequisites

- **SWI-Prolog** 9.x / 11.x (`swipl` on PATH)
- **Python** 3.11+ (`pip install -r python-backend/requirements.txt`)
- **Node.js (LTS)** + **Node-RED** + `@flowfuse/node-red-dashboard`

---

## Quick Start (1 Command on Windows)

Start all three services (SWI-Prolog `:8080`, FastAPI `:8000`, Node-RED `:1880`) in the background with one command:
```powershell
.\start.ps1
```
Optional flags:
- `.\start.ps1 -Seed` — starts everything and seeds the 10 demo food batches.
- `.\start.ps1 -Seed -OpenBrowser` — also opens `http://localhost:1880/dashboard`.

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

## Running Automated Tests

1. **SWI-Prolog Unit Tests (11 cases):**
   ```bash
   swipl -s prolog-engine/tests.pl -g run_tests -t halt
   ```

2. **End-to-End Integration Suite (8 QA scenarios):**
   Ensure Terminal 1 (SWI-Prolog) and Terminal 2 (FastAPI) are running, then run:
   ```bash
   python tests/test_e2e.py
   ```
