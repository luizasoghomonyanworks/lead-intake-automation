import time

import pytest
from fastapi.testclient import TestClient

from lead_intake.api import create_app
from lead_intake.intake import IntakeService
from lead_intake.limiter import RateLimiter

HEADERS = {"X-Webhook-Secret": "s3cret"}


@pytest.fixture
def make_client(storage, pipeline):
    def make(limit=100, webhook_secret="s3cret"):
        service = IntakeService(storage, pipeline)
        return TestClient(create_app(service, RateLimiter(limit, 60), webhook_secret))

    return make


@pytest.fixture
def client(make_client):
    with make_client() as client:
        yield client


def wait_until_done(client, lead_id):
    for _ in range(200):
        body = client.get(f"/api/leads/{lead_id}").json()
        if body["status"] == "done":
            return body
        time.sleep(0.01)
    raise AssertionError(body)


def test_form_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Tell us about your project" in response.text


def test_lead_is_accepted_and_processed(client):
    response = client.post("/api/leads", json={"message": "Hi", "name": "Emma", "email": ""})
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "received"
    # Exactly these two fields: nothing personal is public.
    assert wait_until_done(client, body["id"]) == {"id": body["id"], "status": "done"}


@pytest.mark.parametrize(
    "body",
    [{}, {"message": "  "}, {"message": "x" * 5001}, {"message": "Hi", "name": "x" * 201}],
)
def test_invalid_lead_is_rejected(client, extractor, body):
    assert client.post("/api/leads", json=body).status_code == 422
    assert extractor.calls == []


def test_rejection_does_not_repeat_the_input(client):
    broken = b'{"message": "private \\ud800"}'  # half of a character pair
    response = client.post("/api/leads", content=broken)
    assert response.status_code == 422
    assert "private" not in response.text


def test_repeated_lead_returns_the_first_id(client):
    first = client.post("/api/leads", json={"message": "Hello there"})
    second = client.post("/api/leads", json={"message": "hello  THERE"})
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]


def test_idempotency_key(client):
    def post(message, key):
        headers = {"Idempotency-Key": key}
        return client.post("/api/leads", json={"message": message}, headers=headers)

    first, repeated, other = post("one", "k1"), post("two", "k1"), post("one", "k2")
    assert [r.status_code for r in (first, repeated, other)] == [202, 200, 202]
    assert first.json()["id"] == repeated.json()["id"] != other.json()["id"]


def test_rate_limit(make_client):
    with make_client(limit=2) as client:
        codes = [client.post("/api/leads", json={"message": f"m{n}"}).status_code for n in range(3)]
        assert codes == [202, 202, 429]
        # Partner systems are identified by the secret, not limited by address.
        response = client.post("/api/webhooks/lead", json={"message": "x"}, headers=HEADERS)
        assert response.status_code == 202


def test_webhook_accepts_the_right_secret(client, storage):
    response = client.post("/api/webhooks/lead", json={"message": "Hi"}, headers=HEADERS)
    assert response.status_code == 202
    assert storage.get(response.json()["id"]).source == "webhook"


@pytest.mark.parametrize("headers", [{}, {"X-Webhook-Secret": "wrong"}])
def test_webhook_rejects_a_wrong_secret_before_reading_the_lead(client, headers):
    response = client.post("/api/webhooks/lead", json={}, headers=headers)
    assert response.status_code == 401


def test_webhook_is_disabled_without_a_configured_secret(make_client):
    with make_client(webhook_secret="") as client:
        response = client.post(
            "/api/webhooks/lead", json={"message": "Hi"}, headers={"X-Webhook-Secret": ""}
        )
        assert response.status_code == 403


def test_unknown_lead(client):
    assert client.get("/api/leads/lead_0").status_code == 404


def test_health(client, storage):
    assert client.get("/health").json() == {"status": "ok"}
    storage._connection.execute("DROP TABLE leads")
    assert client.get("/health").status_code == 503


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])
    assert [limiter.allow("a") for _ in range(3)] == [True, True, False]
    assert limiter.allow("b")
    now[0] = 60.0
    assert limiter.allow("a")
