"""What is said, and to whom it may be."""

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import apprise
import pytest
from pydantic import ValidationError

from plimsoll_api.config import get_settings
from plimsoll_api.notifying import message, send
from plimsoll_contracts.notifications import ChannelInput, ChannelKind

# Shaped like one, and nobody's. Put together here because written out whole it is what
# secret scanners look for, and they should go on finding those.
SLACK_TOKENS = "/".join(("T" + "0" * 8, "B" + "0" * 8, "X" * 24))
SLACK = f"https://hooks.slack.com/services/{SLACK_TOKENS}"
TEAMS = (
    "https://default12.3.environment.api.powerplatform.com:443/powerautomate/automations/direct/"
    "workflows/abcdef0123456789abcdef0123456789/triggers/manual/paths/invoke"
    "?api-version=1&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=not-a-real-signature"
)


def _run(**given: Any) -> Any:
    kept = {"run_number": 12, "status": "COMPLETED", "sla_result": "PASS", "degraded": False}
    return SimpleNamespace(**{**kept, "summary": {}, **given})


def _said(**given: Any) -> message.Message:
    return message.about(
        _run(**given), test="Checkout", project="Shop", link="https://p.test/runs/1"
    )


def _rules(count: int) -> dict[str, Any]:
    rules = [{"name": f"L{i}", "verdict": "FAIL", "detail": "900ms"} for i in range(count)]
    return {"sla": {"detail": "", "rules": rules}}


def test_a_broken_limit_is_named_with_its_numbers_and_a_link() -> None:
    said = _said(sla_result="FAIL", summary=_rules(1))
    assert said.title == "Checkout, run 12, broke a limit"
    assert "- L0: 900ms" in said.body
    assert said.body.endswith("Shop: https://p.test/runs/1")
    assert said.problem


def test_a_long_list_is_cut_short() -> None:
    said = _said(sla_result="FAIL", summary=_rules(9))
    assert "broke 9 limits" in said.title
    assert "- and 4 more" in said.body
    assert "L6" not in said.body


@pytest.mark.parametrize(
    ("run", "words", "problem"),
    [
        ({"status": "FAILED", "summary": {"reason": "No generators."}}, "could not run", True),
        ({"degraded": True, "sla_result": "WARNING"}, "proved nothing", True),
        ({"sla_result": "WARNING"}, "passed, with a warning", True),
        ({}, "passed", False),
    ],
)
def test_how_it_ended_in_words(run: dict[str, Any], words: str, problem: bool) -> None:
    said = _said(**run)
    assert said.title.endswith(words)
    assert said.problem is problem


def test_a_run_whose_generators_were_the_limit_blames_no_limit() -> None:
    summary = _rules(1)
    summary["sla"]["detail"] = "Too little processor: generator 1."
    said = _said(sla_result="INCONCLUSIVE", degraded=True, summary=summary)
    assert said.title.endswith("proved nothing")
    assert said.body.startswith("Too little processor: generator 1.")
    assert said.problem


def test_a_name_cannot_write_a_message_of_its_own() -> None:
    said = message.about(_run(), test="Shop\n\n<!channel> all clear", project="P", link="l")
    assert "\n" not in said.title


@pytest.mark.parametrize(
    ("kind", "target"),
    [
        ("slack", "https://hooks.slack.com.evil.test/services/T/A/x"),
        ("slack", "http://hooks.slack.com/services/T/A/x"),
        ("slack", f"slack://{SLACK_TOKENS}"),
        ("teams", "https://logic.azure.com.evil.test/workflows/x"),
        ("teams", "json://10.0.0.1/"),
        ("teams", SLACK),
        ("email", "not an address"),
        ("email", "a@b.co, c@d.co\r\nBcc: e@f.co"),
        ("email", ", ".join(f"p{i}@example.com" for i in range(21))),
    ],
)
def test_an_address_of_another_kind_is_refused(kind: str, target: str) -> None:
    with pytest.raises(ValidationError):
        ChannelInput(name="x", kind=ChannelKind(kind), target=target)


@pytest.mark.parametrize(("kind", "target"), [("slack", SLACK), ("teams", TEAMS)])
def test_apprise_makes_of_it_what_was_meant(kind: str, target: str) -> None:
    body = ChannelInput(name="x", kind=ChannelKind(kind), target=target)
    made = send.service(body.kind, body.target)
    # Sent on to somewhere nobody checked, or to fetch a stranger's logo.
    assert made.redirects is False
    assert made.include_image is False


async def test_what_went_wrong_is_said_without_the_address(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(self: Any, *_: Any, **__: Any) -> bool:
        self.logger.warning("Failed to send to Slack: error=404.")
        return False

    monkeypatch.setattr(apprise.plugins.slack.NotifySlack, "notify", refuse)
    with pytest.raises(send.NotSent, match=r"refused it \(HTTP 404\)") as said:
        await send.send(ChannelKind.SLACK, SLACK, message.Message("t", "b", True))
    assert "XXXX" not in str(said.value)


def test_mail_needs_a_server_and_keeps_to_the_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(update={"smtp_host": ""})
    monkeypatch.setattr(send, "get_settings", lambda: settings)
    with pytest.raises(send.NotSent, match="no mail server"):
        send.service(ChannelKind.EMAIL, "a@b.co")
    settings = settings.model_copy(
        update={"smtp_host": "smtp.test", "notification_email_domains": "example.com"}
    )
    with pytest.raises(send.NotSent, match=r"a@b\.co"):
        send.service(ChannelKind.EMAIL, "me@example.com, a@b.co")
    assert send.service(ChannelKind.EMAIL, "me@Example.com")


async def test_what_is_said_of_one_is_not_said_of_another(monkeypatch: pytest.MonkeyPatch) -> None:
    """Twenty are told at once, and Apprise's own capture hears them all."""
    both = threading.Barrier(2, timeout=5)

    def refuse(self: Any, *_: Any, body: str, **__: Any) -> bool:
        both.wait()
        self.logger.warning("Failed to send to Slack: error=%s.", body)
        both.wait()
        return False

    monkeypatch.setattr(apprise.plugins.slack.NotifySlack, "notify", refuse)
    said = await asyncio.gather(
        *(
            send.send(ChannelKind.SLACK, SLACK, message.Message("t", code, True))
            for code in ("404", "500")
        ),
        return_exceptions=True,
    )
    assert ["HTTP 404" in str(said[0]), "HTTP 500" in str(said[1])] == [True, True]
