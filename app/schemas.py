from datetime import datetime
from typing import Any

from pydantic import BaseModel, HttpUrl


class DispatchRequest(BaseModel):
    destinationUrl: HttpUrl
    eventId: str
    payload: dict[str, Any]


class DispatchResponse(BaseModel):
    status: str
    jobId: str


class AttemptOut(BaseModel):
    attemptNumber: int
    statusCode: int | None
    error: str | None
    durationMs: float
    outcome: str
    createdAt: datetime


class JobOut(BaseModel):
    jobId: str
    eventId: str
    destinationUrl: str
    status: str
    attempts: int
    nextAttemptAt: datetime | None
    lastError: str | None
    createdAt: datetime
    updatedAt: datetime
    deliveryAttempts: list[AttemptOut]
