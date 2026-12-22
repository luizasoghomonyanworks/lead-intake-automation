"""HTTP layer: the form page and the JSON API."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from .intake import IntakeService
from .limiter import RateLimiter
from .models import LeadIn, Status

FORM_PAGE = Path(__file__).with_name("form.html")

IdempotencyKey = Annotated[str | None, Header(max_length=200)]


class LeadStatus(BaseModel):
    """The only things the API tells about a lead: no names, contacts or texts."""

    id: str
    status: Status


def create_app(service: IntakeService, limiter: RateLimiter, webhook_secret: str) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await service.start()
        yield
        await service.stop()

    app = FastAPI(title="Lead Intake", lifespan=lifespan)
    page = FORM_PAGE.read_text(encoding="utf-8")

    def limit_rate(request: Request) -> None:
        if not limiter.allow(request.client.host if request.client else "unknown"):
            raise HTTPException(429, "Too many requests, please try again in a minute")

    def check_secret(x_webhook_secret: Annotated[str, Header()] = "") -> None:
        if not webhook_secret:
            raise HTTPException(403, "The webhook is disabled: WEBHOOK_SECRET is not set")
        # compare_digest takes the same time for any wrong value, so timing reveals nothing.
        if not secrets.compare_digest(x_webhook_secret.encode(), webhook_secret.encode()):
            raise HTTPException(401, "Wrong or missing X-Webhook-Secret")

    async def accept(
        data: LeadIn, channel: str, idempotency_key: str | None, response: Response
    ) -> LeadStatus:
        lead, is_new = await service.submit(data, channel, idempotency_key)
        response.status_code = 202 if is_new else 200
        return LeadStatus(id=lead.id, status=lead.status)

    @app.exception_handler(RequestValidationError)
    async def explain_invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        # FastAPI's own answer repeats the input, which is customer data.
        details = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()]
        return JSONResponse({"detail": details}, status_code=422)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def form() -> str:
        return page

    @app.post("/api/leads", status_code=202, dependencies=[Depends(limit_rate)])
    async def create_lead(
        data: LeadIn, response: Response, idempotency_key: IdempotencyKey = None
    ) -> LeadStatus:
        return await accept(data, "form", idempotency_key, response)

    @app.post("/api/webhooks/lead", status_code=202, dependencies=[Depends(check_secret)])
    async def receive_webhook(
        data: LeadIn, response: Response, idempotency_key: IdempotencyKey = None
    ) -> LeadStatus:
        return await accept(data, "webhook", idempotency_key, response)

    @app.get("/api/leads/{lead_id}")
    async def lead_status(lead_id: str) -> LeadStatus:
        status = await service.status(lead_id)
        if status is None:
            raise HTTPException(404, "Unknown lead")
        return LeadStatus(id=lead_id, status=status)

    @app.get("/health")
    async def health() -> dict[str, str]:
        try:
            await service.check()
        except sqlite3.Error:
            raise HTTPException(503, "The database is not available") from None
        return {"status": "ok"}

    return app
