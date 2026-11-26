from fastapi import FastAPI

app = FastAPI(title="Webhook Dispatcher")


@app.get("/health")
async def health():
    return {"status": "ok"}