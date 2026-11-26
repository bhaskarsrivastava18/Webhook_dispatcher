import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import Base, engine, get_db
from app.models import Job
from app.receivers import router as receivers_router
from app.schemas import AttemptOut, DispatchRequest, DispatchResponse, JobOut
from app.worker import reset_stuck_jobs, worker_loop


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    await asyncio.to_thread(reset_stuck_jobs)
    task = asyncio.create_task(worker_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Webhook Dispatcher", lifespan=lifespan)
app.include_router(receivers_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/api/webhooks/dispatch", status_code=202)
def dispatch(body: DispatchRequest, db: Session = Depends(get_db)) -> DispatchResponse:
    dest_url = str(body.destinationUrl)

    existing = db.query(Job).filter_by(event_id=body.eventId, destination_url=dest_url).first()
    if existing:
        return DispatchResponse(status=existing.status, jobId=existing.id)

    job = Job(
        event_id=body.eventId,
        destination_url=dest_url,
        payload=body.payload,
    )
    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except IntegrityError:
        db.rollback()
        existing = db.query(Job).filter_by(event_id=body.eventId, destination_url=dest_url).first()
        return DispatchResponse(status=existing.status, jobId=existing.id)

    return DispatchResponse(status="queued", jobId=job.id)


@app.get("/api/webhooks/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)) -> JobOut:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    return JobOut(
        jobId=job.id,
        eventId=job.event_id,
        destinationUrl=job.destination_url,
        status=job.status,
        attempts=job.attempts,
        nextAttemptAt=job.next_attempt_at,
        lastError=job.last_error,
        createdAt=job.created_at,
        updatedAt=job.updated_at,
        deliveryAttempts=[
            AttemptOut(
                attemptNumber=a.attempt_number,
                statusCode=a.status_code,
                error=a.error,
                durationMs=a.duration_ms,
                outcome=a.outcome,
                createdAt=a.created_at,
            )
            for a in job.delivery_attempts
        ],
    )
