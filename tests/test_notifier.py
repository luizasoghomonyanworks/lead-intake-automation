import json

import httpx
import pytest
from conftest import make_extraction, make_lead

from lead_intake.errors import StepError
from lead_intake.models import Priority
from lead_intake.notifier import TelegramNotifier, format_card, format_review_card

TOKEN = "123:secret"


def notifier(respond):
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    return TelegramNotifier(TOKEN, "42", client)


async def failure(respond) -> StepError:
    with pytest.raises(StepError) as caught:
        await notifier(respond).send("hi")
    assert TOKEN not in str(caught.value)
    return caught.value


async def test_message_is_sent_as_html():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {}})

    await notifier(respond).send("<b>hi</b>")
    assert requests[0].url.path == f"/bot{TOKEN}/sendMessage"
    body = json.loads(requests[0].content)
    assert (body["chat_id"], body["text"], body["parse_mode"]) == ("42", "<b>hi</b>", "HTML")


async def test_rate_limit_is_temporary_and_says_how_long():
    body = {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 9}}
    error = await failure(lambda request: httpx.Response(429, json=body))
    assert (error.temporary, error.retry_after) == (True, 9)


async def test_wrong_chat_is_permanent():
    body = {"ok": False, "description": "Bad Request: chat not found"}
    error = await failure(lambda request: httpx.Response(400, json=body))
    assert not error.temporary
    assert "chat not found" in str(error)


async def test_gateway_error_without_json_is_temporary():
    error = await failure(lambda request: httpx.Response(502, text="<html>"))
    assert error.temporary


async def test_network_error_is_temporary_and_hides_the_url():
    def respond(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    assert (await failure(respond)).temporary


def test_card():
    extraction = make_extraction(
        contact_name="Emma",
        phone="+15550100142",
        budget_min=4000,
        budget_max=5000,
        budget_currency="USD",
        deadline="2027-01-31",
        deadline_text="by the end of next month",
        missing_info=["logo", "domain"],
    )
    card = format_card(make_lead(), extraction, Priority.HOT, "https://sheet.example/1")
    assert card.splitlines() == [
        "🔥 <b>HOT</b> · website",
        "A website for a bakery.",
        "",
        "<b>Contact:</b> Emma, emma@bakery.example, +15550100142",
        "<b>Budget:</b> 4000-5000 USD",
        "<b>Deadline:</b> 2027-01-31 (“by the end of next month”)",
        "<b>Ask:</b> logo; domain",
        "",
        '<code>lead_1</code> · <a href="https://sheet.example/1">Open table</a>',
    ]


def test_card_without_optional_data():
    card = format_card(make_lead(), make_extraction(email=None), Priority.COLD, None)
    assert "not given" in card
    assert "Budget" not in card and "Ask" not in card and "href" not in card


def test_card_escapes_html():
    extraction = make_extraction(summary="<b>x</b> & <a href='http://evil.example'>y</a>")
    card = format_card(make_lead(), extraction, Priority.WARM, None)
    assert "&lt;b&gt;x&lt;/b&gt; &amp; &lt;a" in card
    assert "<a " not in card


def test_review_card_has_the_escaped_and_cut_text():
    lead = make_lead(message="<i>" + "word " * 1000, email="emma@bakery")
    card = format_review_card(lead, None)
    assert "NEEDS REVIEW" in card and "&lt;i&gt;word" in card and "emma@bakery" in card
    assert len(card) < 1300
