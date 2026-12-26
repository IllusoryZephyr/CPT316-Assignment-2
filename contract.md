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
  "allergens": ["peanuts", "egg"],
  "donor_name": "Desasiswa Cafe A"
}
```

**Field Constraints:**
- `item_name`: `string`, non-empty (trimmed).
- `category`: `string`, one of `"cooked"`, `"dairy"`, `"produce"`, `"packaged"` (normalized to lowercase).
- `weight_kg`: `number` (`> 0`).
- `hours_to_expiry`: `number` (can be `<= 0` for already-expired items).
- `storage_temp_c`: `number` (`-50.0` to `150.0`).
- `halal`: `boolean`.
- `allergens`: `array[string]` (normalized to lowercase, e.g., `["peanuts", "egg"]`).
- `donor_name`: `string`, non-empty (trimmed).

### 2.2 Python → SWI-Prolog (`POST /evaluate`)

Same core fields as above, plus `risk_score` (`number`, `0.0`–`100.0`) computed polymorphically by Python's `FoodBatch` subclass, and an optional `recipients` array (human-donation `CHARITY` recipients loaded from SQLite; when omitted, Prolog falls back to static `recipients.pl` facts):

```json
{
  "item_name": "Nasi Lemak",
  "category": "cooked",
  "weight_kg": 4.5,
  "hours_to_expiry": 3.0,
  "storage_temp_c": 5.0,
  "halal": true,
  "allergens": ["peanuts", "egg"],
  "donor_name": "Desasiswa Cafe A",
  "risk_score": 65.0,
  "recipients": [
    {
      "name": "USM Student Food Bank",
      "needs_halal": true,
      "has_cold_storage": true,
      "max_capacity_kg": 15.0,
      "blocked_allergens": ["peanuts", "tree_nuts"]
    }
  ]
}
```

### 2.3 SWI-Prolog → Python → Node-RED (Decision Response)

```json
{
  "action": "DONATE",
  "priority": "HIGH",
  "matched_recipient": "Penang Soup Kitchen",
  "reason": "Safe cooked food within 6.0h window; matches halal, cold-storage, capacity, and allergen requirements."
}
```

**Allowed Values:**
- `action`: `"DONATE"` | `"DISCOUNT"` | `"COMPOST"` | `"DISCARD"`
- `priority`: `"HIGH"` | `"MEDIUM"` | `"LOW"`
- `matched_recipient`: `string` (recipient name, `"Campus Discount Corner"`, `"USM Campus Compost Centre"`, or `"None"`)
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
| `PUT` / `PATCH` | `/api/recipients/{id}` | Update recipient name, halal/cold-storage flags, capacity, or allergens | `200 OK` |
| `DELETE` | `/api/recipients/{id}` | Remove a recipient | `200 OK` |

---

## 4. SWI-Prolog HTTP Endpoints & Predicates (`http://localhost:8080`)

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check (`{"status": "ok", ...}`) |
| `GET` | `/recipients` | List encoded `recipient/5` facts |
| `POST` | `/evaluate` | Evaluate `food(Category, WeightKg, Hours, Temp, Halal, Allergens, RiskScore)` via `decide_action/5` |

Core exported predicates:
- `recipients:recipient(Name, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens)`
- `rules:unsafe_food(Category, Hours, Temp)`
- `rules:compostable(Category)`
- `rules:eligible_recipient(Category, WeightKg, Halal, Allergens, RecipientName)`
- `rules:decide_action(FoodTerm, Action, Priority, MatchedRecipient, Reason)`

---

## 5. SQLite Tables (`python-backend/food_redistribution.db`)

1. **`food_batches`**: `id`, `item_name`, `category`, `weight_kg`, `hours_to_expiry`, `storage_temp_c`, `halal`, `allergens_json`, `donor_name`, `risk_score`, `status`, `created_at`, `updated_at`
2. **`decisions`**: `id`, `batch_id` (FK), `action`, `priority`, `matched_recipient`, `reason`, `evaluated_at`
3. **`recipients`**: `id`, `name`, `needs_halal`, `has_cold_storage`, `max_capacity_kg`, `blocked_allergens_json`, `recipient_type`

---

## 6. HTTP Error Contract

- **`422 Unprocessable Entity`**: Invalid input payload (e.g., `weight_kg <= 0`, empty `item_name`, unknown `category`).
- **`404 Not Found`**: Batch ID does not exist.
- **`503 Service Unavailable`**: SWI-Prolog rule server is unreachable or timed out:
```json
{
  "error_code": "PROLOG_UNAVAILABLE",
  "detail": "SWI-Prolog rule engine at http://localhost:8080/evaluate is unreachable. Please ensure server.pl is running."
}
```
