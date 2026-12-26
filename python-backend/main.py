"""FastAPI Application Entrypoint for the Food Redistribution & Expiry Rule Engine."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Ensure sibling modules resolve cleanly regardless of working directory
_CURRENT_DIR = Path(__file__).resolve().parent
if str(_CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(_CURRENT_DIR))

from database import BatchChangedError, DatabaseManager, DuplicateRecipientError
from models import (
    FoodBatchCreate,
    RecipientCreate,
    RecipientUpdate,
    SimulateTimeRequest,
    StatusUpdateRequest,
)
from services import (
    BatchNotFoundError,
    FoodManagementService,
    RecipientNotFoundError,
    RuleEngineClient,
    RuleEngineResponseError,
    RuleEngineUnavailableError,
)


db_manager = DatabaseManager()
rule_client = RuleEngineClient()
service = FoodManagementService(db=db_manager, rule_client=rule_client)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db_manager.init_db()
    yield


app = FastAPI(
    title="Food Redistribution & Expiry Rule Engine API",
    description="OOP Python + FastAPI + SQLite bridge between Node-RED and SWI-Prolog.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RuleEngineUnavailableError)
async def prolog_unavailable_handler(_request: Request, exc: RuleEngineUnavailableError):
    return JSONResponse(
        status_code=503,
        content={
            "error_code": "PROLOG_UNAVAILABLE",
            "detail": str(exc),
        },
    )


@app.exception_handler(BatchNotFoundError)
async def batch_not_found_handler(_request: Request, exc: BatchNotFoundError):
    return JSONResponse(
        status_code=404,
        content={
            "error_code": "BATCH_NOT_FOUND",
            "detail": str(exc),
        },
    )


@app.exception_handler(RuleEngineResponseError)
async def prolog_response_handler(_request: Request, exc: RuleEngineResponseError):
    return JSONResponse(
        status_code=502,
        content={"error_code": "PROLOG_INVALID_RESPONSE", "detail": str(exc)},
    )


@app.exception_handler(BatchChangedError)
async def batch_changed_handler(_request: Request, exc: BatchChangedError):
    return JSONResponse(
        status_code=409,
        content={"error_code": "BATCH_CHANGED", "detail": str(exc)},
    )


@app.exception_handler(RecipientNotFoundError)
async def recipient_not_found_handler(_request: Request, exc: RecipientNotFoundError):
    return JSONResponse(
        status_code=404,
        content={"error_code": "RECIPIENT_NOT_FOUND", "detail": str(exc)},
    )


@app.exception_handler(DuplicateRecipientError)
async def duplicate_recipient_handler(_request: Request, exc: DuplicateRecipientError):
    return JSONResponse(
        status_code=409,
        content={"error_code": "DUPLICATE_RECIPIENT", "detail": str(exc)},
    )


@app.get("/health")
def health_check():
    prolog_status = "ok"
    try:
        rule_client.health()
    except RuleEngineUnavailableError:
        prolog_status = "unreachable"
    return {
        "status": "ok",
        "service": "python-fastapi-backend",
        "port": 8000,
        "prolog_status": prolog_status,
    }


@app.post("/api/batches", status_code=201)
def create_batch(payload: FoodBatchCreate):
    return service.create_and_evaluate_batch(payload)


@app.get("/api/batches")
def list_batches(status: Optional[str] = Query(default=None)):
    return {"batches": service.list_batches(status=status)}


@app.get("/api/batches/expiring")
def list_expiring_batches(hours: float = Query(default=4.0, ge=0.0, le=168.0)):
    batches = service.get_expiring_batches(within_hours=hours)
    return {"within_hours": hours, "count": len(batches), "batches": batches}


@app.get("/api/batches/{batch_id}")
def get_batch(batch_id: int):
    return service.get_batch(batch_id)


@app.patch("/api/batches/{batch_id}/status")
def update_batch_status(batch_id: int, payload: StatusUpdateRequest):
    return service.update_status(batch_id, payload.status)


@app.post("/api/batches/{batch_id}/re-evaluate")
def re_evaluate_batch(batch_id: int):
    return service.re_evaluate_batch(batch_id)


@app.post("/api/simulate-time")
def simulate_time(payload: SimulateTimeRequest = SimulateTimeRequest()):
    return service.simulate_time_passing(hours=payload.hours)


@app.get("/api/summary")
def get_summary():
    return service.get_summary()


@app.get("/api/recipients")
def list_recipients():
    return {"recipients": service.list_recipients()}


@app.get("/api/recipients/{recipient_id}")
def get_recipient(recipient_id: int):
    return service.get_recipient(recipient_id)


@app.post("/api/recipients", status_code=201)
def create_recipient(payload: RecipientCreate):
    return service.create_recipient(payload)


@app.put("/api/recipients/{recipient_id}")
@app.patch("/api/recipients/{recipient_id}")
def update_recipient(recipient_id: int, payload: RecipientUpdate):
    return service.update_recipient(recipient_id, payload)


@app.delete("/api/recipients/{recipient_id}")
def delete_recipient(recipient_id: int):
    return service.delete_recipient(recipient_id)
