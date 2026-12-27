# System Contract — Food Redistribution & Expiry Rule Engine

This document locks down the shared interfaces, ports, JSON payloads, SQLite schema, and error codes across all three runtime layers so all four team members can develop and test in parallel.

---

## 1. Software Versions & Local Ports

| Layer | Language / Paradigm | Software / Packages | Local Port | Base URL |
| :--- | :--- | :--- | :--- | :--- |
| **UI & Event Hub** | JavaScript (Event-Driven / Flow-Based) | Node.js LTS, Node-RED, `@flowfuse/node-red-dashboard` (Dashboard 2.0) | `1880` | `http://localhost:1880/dashboard` |
| **Application Backend & DB** | Python 3.11+ (Object-Oriented) | `fastapi`, `uvicorn`, `httpx`, `pydantic`, `sqlite3` | `8000` | `http://localhost:8000` |
| **Rule Engine** | Prolog (Logic / Declarative) | SWI-Prolog 9+ / 11+ (`thread_httpd`, `http_dispatch`, `http_json`) | `8080` | `http://localhost:8080` |

---

## 2. Shared JSON Data Contracts

### 2.1 Node-RED → Python (`POST /api/batches`)

```json
{
  "item_name": "Nasi Lemak",
  "category": "cooked",
  "weight_kg": 4.5,
  "hours_to_expiry": 3.0,
  "storage_temp_c": 5.0,
  "halal": true,
  "sealed": false,
  "contaminated": false,
  "allergens": ["peanuts", "egg"],
  "donor_name": "Desasiswa Cafe A"
}
```

**Field Constraints:**
- `item_name` and `donor_name` must each contain 1–120 characters after trimming.
- `category`: `string`, one of `"cooked"`, `"dairy"`, `"produce"`, `"packaged"` (normalized to lowercase).
- `weight_kg` must be greater than zero and at most 5000.
- `hours_to_expiry` ranges from −720 to 8760. A value of zero or less means expired. Simulated time stops counting at −720 for each expired batch.
- `storage_temp_c`: `number` (`-50.0` to `150.0`).
- `halal`: `boolean`.
- `sealed` and `contaminated` are optional booleans. Both default to false for earlier clients and stored batches. Reported contamination always triggers `DISCARD`. A sealed or packaged batch that fails an expiry or temperature check also goes to `DISCARD`.
- `allergens`: `array[string]` (normalized to lowercase, e.g., `["peanuts", "egg"]`).

### 2.2 Python → SWI-Prolog (`POST /evaluate`)

Python adds the required `risk_score` (0–100) calculated by each `FoodBatch` subclass and the current charity and compost lists from SQLite. The score is advisory. The Prolog rules decide eligibility using the actual batch fields.

```json
{
  "item_name": "Nasi Lemak",
  "category": "cooked",
  "weight_kg": 4.5,
  "hours_to_expiry": 3.0,
  "storage_temp_c": 5.0,
  "halal": true,
  "sealed": false,
  "contaminated": false,
  "allergens": ["peanuts", "egg"],
  "donor_name": "Desasiswa Cafe A",
  "risk_score": 52.5,
  "recipients": [
    {
      "name": "USM Student Food Bank",
      "needs_halal": true,
      "has_cold_storage": true,
      "max_capacity_kg": 15.0,
      "current_load_kg": 0.0,
      "blocked_allergens": ["peanuts", "tree_nuts"]
    },
    {
      "name": "Penang Soup Kitchen",
      "needs_halal": true,
      "has_cold_storage": true,
      "max_capacity_kg": 20.0,
      "current_load_kg": 0.0,
      "blocked_allergens": ["shellfish"]
    }
  ],
  "compost_facilities": [
    {
      "name": "USM Campus Compost Centre",
      "max_capacity_kg": 100.0,
      "current_load_kg": 0.0
    }
  ]
}
```

Both destination types must satisfy `weight_kg + current_load_kg <= max_capacity_kg`.
The maximum must be positive and at most 10,000 kg. An omitted load defaults to zero.
Prolog tries destinations in list order. An empty `compost_facilities` array disables composting.
Omitting the array selects the default facility for older clients. The backend always sends both arrays.

Only a pending batch's latest donation or compost decision reserves space.
Reservations follow the recipient ID through renames. The audit history keeps the name used at evaluation.
Re-evaluating a batch excludes its old assignment. Simulations rebuild all pending loads in
order of earliest expiry, then lowest batch ID. Before committing, SQLite checks that the
selected destinations still have capacity. Collection, cancellation and completion free the space.

### 2.3 SWI-Prolog → Python → Node-RED (Decision Response)

```json
{
  "action": "DONATE",
  "priority": "HIGH",
  "matched_recipient": "Penang Soup Kitchen",
  "reason": "Safe cooked food within 6.0h window (3.0h left) meets halal, cold-storage, capacity, and allergen requirements for Penang Soup Kitchen."
}
```

**Allowed Values:**
- `action`: `"DONATE"` | `"DISCOUNT"` | `"COMPOST"` | `"DISCARD"`
- `priority`: `"HIGH"` | `"MEDIUM"` | `"LOW"`
- `matched_recipient`: `string` (recipient name, `"Campus Discount Corner"`, compost facility name, or `"None"`)
- `reason`: `string` (human-readable explanation of the rule that fired)

---

## 3. FastAPI REST Endpoints (`http://localhost:8000`)

| Method | Path | Description | Success Status |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Backend health check | `200 OK` |
| `POST` | `/api/batches` | Create `FoodBatch` subclass, evaluate via Prolog, save to SQLite | `201 Created` |
| `GET` | `/api/batches` | List all batches with latest decision (optional `?status=PENDING`) | `200 OK` |
| `GET` | `/api/batches/expiring` | List active `PENDING` batches within `?hours=4.0` or `priority=HIGH` | `200 OK` |
| `GET` | `/api/batches/{id}` | Get single batch with full decision audit history | `200 OK` |
| `PATCH` | `/api/batches/{id}/status` | Update status (`PENDING`, `COLLECTED`, `COMPLETED`, `CANCELLED`) | `200 OK` |
| `POST` | `/api/batches/{id}/re-evaluate` | Re-run SWI-Prolog evaluation for an existing batch | `200 OK` |
| `POST` | `/api/simulate-time` | Decrement `hours_to_expiry` across active batches & re-evaluate | `200 OK` |
| `GET` | `/api/summary` | Aggregate total `weight_kg` and count by action for charts | `200 OK` |
| `GET` | `/api/recipients` | List configured recipients/facilities and current assigned load | `200 OK` |
| `GET` | `/api/recipients/{id}` | Get single recipient with current assigned load | `200 OK` |
| `POST` | `/api/recipients` | Add a new recipient (`CHARITY` or `COMPOST`) | `201 Created` |
| `PATCH` | `/api/recipients/{id}` | Update recipient name, halal/cold-storage flags, capacity, or allergens | `200 OK` |
| `DELETE` | `/api/recipients/{id}` | Remove a recipient | `200 OK` |

---

## 4. SWI-Prolog HTTP Endpoints & Predicates (`http://localhost:8080`)

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check (`{"status": "ok", ...}`) |
| `POST` | `/evaluate` | Validate the JSON payload and evaluate `food(Category, WeightKg, Hours, Temp, Halal, Allergens, RiskScore, Sealed, Contaminated)` via `decide_action/7` |

Core exported predicates:
- `recipients:default_recipients(RecipientList)`
- `recipients:default_compost_facilities(FacilityList)`
- `rules:unsafe_food(Category, Hours, Temp)`
- `rules:compostable(Category)`
- `rules:eligible_recipient(Category, WeightKg, Halal, Allergens, RecipientList, RecipientName)`
- `server:validate_request(Dict, Food, Charities, Facilities)`
- `rules:decide_action(Food, Charities, Facilities, Action, Priority, Name, Reason)`. The six-argument version omits `Facilities` and uses the default. Both accept the original seven-field food term with the flags defaulted to false.

---

## 5. SQLite Tables (`python-backend/food_redistribution.db`)

1. **`food_batches`**: `id`, `item_name`, `category`, `weight_kg`, `hours_to_expiry`, `storage_temp_c`, `halal`, `sealed`, `contaminated`, `allergens_json`, `donor_name`, `risk_score`, `status`, `created_at`, `updated_at`
2. **`decisions`**: `id`, `batch_id` (FK), `action`, `priority`, `matched_recipient`, `recipient_id` (nullable FK), `reason`, `evaluated_at`
3. **`recipients`**: `id`, `name`, `needs_halal`, `has_cold_storage`, `max_capacity_kg`, `blocked_allergens_json`, `recipient_type`

---

## 6. HTTP Error Contract

- **`400 Bad Request`** from Prolog returns `{"error_code":"INVALID_REQUEST","detail":"..."}` for malformed JSON or invalid evaluation fields.
- **`409 Conflict`** from FastAPI returns `BATCH_CHANGED` if a batch or recipient's available capacity changes during evaluation. The transaction rolls back.
- **`502 Bad Gateway`** from FastAPI returns `PROLOG_INVALID_RESPONSE` for an upstream rejection or unusable decision.
- **`422 Unprocessable Entity`**: Invalid input payload (e.g., `weight_kg <= 0`, empty `item_name`, unknown `category`).
- **`404 Not Found`**: Batch ID does not exist.
- **`503 Service Unavailable`**: SWI-Prolog rule server is unreachable or timed out:
```json
{
  "error_code": "PROLOG_UNAVAILABLE",
  "detail": "SWI-Prolog rule engine at http://localhost:8080/evaluate is unreachable. Please ensure server.pl is running."
}
```
