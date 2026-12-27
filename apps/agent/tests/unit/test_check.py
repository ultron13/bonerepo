"""One user's way through a plan: how the plan is made to do it, and what is told of it."""

import time
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from defusedxml import ElementTree

from plimsoll_agent import check
from plimsoll_agent.plan import once
from plimsoll_agent.scrub import Scrubber
from plimsoll_contracts.check import LONGEST_TEXT, MOST_STEPS, CheckReport

STORED = {"API_TOKEN": "s3cr3t-value/1", "REGION": "eu"}


def _sample(
    name: str = "Login",
    *,
    ok: bool = True,
    tag: str = "httpSample",
    inside: str = "",
    **texts: str,
) -> str:
    tags = {"url": "java.net.URL"}
    said = "".join(
        f'<{tags.get(tag, tag)} class="java.lang.String">{escape(text)}</{tags.get(tag, tag)}>'
        for tag, text in texts.items()
    )
    return (
        f'<{tag} t="12" s="{str(ok).lower()}" lb="{name}" rc="200" rm="OK">{inside}{said}</{tag}>\n'
    )


def _read(
    tmp_path: Path, body: str, *, log: str = "", closed: bool = True, stored: bool = True
) -> CheckReport:
    recording = tmp_path / "recording.xml"
    end = "</testResults>\n" if closed else ""
    recording.write_text(f'<?xml version="1.0"?>\n<testResults version="1.2">\n{body}{end}')
    (tmp_path / "jmeter.log").write_text(log)
    scrubber = Scrubber(STORED if stored else {})
    report = check.read(recording, tmp_path / "jmeter.log", scrubber)
    # What the control plane will hold it to.
    return CheckReport.model_validate_json(report.model_dump_json())


def test_an_assertion_that_fails_shows_what_was_said_and_what_was_expected(tmp_path: Path) -> None:
    held = "<assertionResult><name>Is fast</name><failure>false</failure></assertionResult>"
    broken = (
        "<assertionResult><name>Welcomes</name><failure>true</failure><error>false</error>"
        "<failureMessage>expected to contain /Welcome/</failureMessage></assertionResult>"
    )
    report = _read(
        tmp_path,
        _sample(
            ok=False,
            inside=held + broken,
            method="POST",
            url="https://shop.test/login",
            queryString="user=ann",
            requestHeader="Accept: */*",
            responseHeader="HTTP/1.1 200 OK",
            responseData="<h1>Try again</h1>",
        ),
    )
    [step] = report.steps
    assert (report.total, report.failed, report.finished) == (1, 1, True)
    assert [(item.name, item.message) for item in step.problems] == [
        ("Welcomes", "expected to contain /Welcome/")
    ]
    assert (step.method, step.url, step.request_body) == (
        "POST",
        "https://shop.test/login",
        "user=ann",
    )
    assert step.response_body == "<h1>Try again</h1>"
    assert (step.code, step.elapsed_ms, step.cut) == ("200", 12, False)


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("Authorization: Digest abc", "Authorization: [hidden]"),
        ("Accept: x\nSet-Cookie: sid=1; Path=/", "Accept: x\nSet-Cookie: [hidden]"),
        ("X-Api-Key: 12", "X-Api-Key: [hidden]"),
        ("user=ann&password=hunter2&x=1", "user=ann&password=[hidden]&x=1"),
        ('{"access_token": "ab\\"c", "n": 1}', '{"access_token": "[hidden]", "n": 1}'),
        ('{"token":123,"n":1}', '{"token":"[hidden]","n":1}'),
        ('{"clientSecret":"never closed', '{"clientSecret":"[hidden]"'),
        ("<userPassword>abc</userPassword>", "<userPassword>[hidden]</userPassword>"),
        ("sent Bearer abcdefghijk now", "sent Bearer [hidden] now"),
        ("https://a.test/?api_key=zz#x", "https://a.test/?api_key=[hidden]"),
        # Not secrets, however they look.
        ("Content-Type: text/html", "Content-Type: text/html"),
        ('{"status": "ok"}', '{"status": "ok"}'),
        ("The bearer of news", "The bearer of news"),
    ],
)
def test_what_is_secret_by_its_name_is_hidden(said: str, shown: str) -> None:
    assert check.hide(said) == shown


def test_stored_values_are_left_out_of_everything(tmp_path: Path) -> None:
    value = STORED["API_TOKEN"]
    both = f"{value} s3cr3t-value%2F1"
    failed = (
        "<assertionResult><name>n</name><failure>true</failure>"
        f"<failureMessage>not {value}</failureMessage></assertionResult>"
    )
    report = _read(
        tmp_path,
        _sample(
            f"Ask {value}",
            ok=False,
            inside=failed,
            url=f"https://a.test/{both}",
            queryString=both,
            requestHeader=f"X-One: {both}",
            responseHeader=f"X-Two: {both}",
            responseData="." * (LONGEST_TEXT - 5) + value,
        ),
        log=f"2026 WARN o.a.j.X: said {value}\n",
    )
    text = report.model_dump_json()
    assert "s3cr3t" not in text
    assert "[API_TOKEN]" in text
    # Cut after it was cleaned: not even the beginning of it is there.
    assert report.steps[0].cut


def test_a_long_plan_keeps_room_for_what_failed(tmp_path: Path) -> None:
    fine = "".join(_sample(f"a{at}") for at in range(150))
    broken = "".join(_sample(f"b{at}", ok=False) for at in range(150))
    report = _read(tmp_path, fine + broken)
    assert (report.total, report.failed) == (300, 150)
    assert len(report.steps) == MOST_STEPS
    assert sum(not step.ok for step in report.steps) == MOST_STEPS // 2


def test_a_transaction_that_is_one_with_its_requests_is_opened(tmp_path: Path) -> None:
    inside = _sample("Open") + _sample("Pay", ok=False)
    report = _read(tmp_path, _sample("Buy", ok=False, tag="sample", inside=inside))
    assert [step.name for step in report.steps] == ["Open", "Pay", "Buy"]


def test_a_redirect_is_part_of_its_request(tmp_path: Path) -> None:
    report = _read(tmp_path, _sample("Home", inside=_sample("https://a.test/moved")))
    assert [step.name for step in report.steps] == ["Home"]


def test_a_check_that_was_cut_off_says_what_there_is(tmp_path: Path) -> None:
    report = _read(tmp_path, _sample("First") + '<httpSample t="1" s="true" lb="Sec', closed=False)
    assert [step.name for step in report.steps] == ["First"]
    assert not report.finished


def test_characters_that_xml_cannot_hold_do_not_end_it(tmp_path: Path) -> None:
    body = _sample("Binary").replace(
        "</httpSample>", "<responseData>a&#x0;b&#xffff;c&#x1F600;</responseData></httpSample>"
    )
    report = _read(tmp_path, body + _sample("After"))
    assert [step.name for step in report.steps] == ["Binary", "After"]
    assert report.steps[0].response_body == "a\ufffdb\ufffdc\U0001f600"


def test_an_engine_that_never_began_still_says_why(tmp_path: Path) -> None:
    log = tmp_path / "jmeter.log"
    log.write_text("1 INFO fine\n2 ERROR o.a.j.JMeter: Error in NonGUIDriver\n")
    report = check.read(tmp_path / "none.xml", log, Scrubber({}))
    assert (report.total, report.finished) == (0, False)
    assert report.log == ["2 ERROR o.a.j.JMeter: Error in NonGUIDriver"]


def test_an_answer_made_to_be_slow_to_look_through_is_not() -> None:
    """The target writes it, and the generator reads it."""
    began = time.monotonic()
    for text in ("token" * 50_000, '"' + "a" * 250_000, "<token " * 30_000, '"token":"' * 25_000):
        check.hide(text)
    # Far less than this. One that looks back at every step needs half a minute.
    assert time.monotonic() - began < 5


PLAN = """<jmeterTestPlan><hashTree><TestPlan testname="P"/><hashTree>
<SetupThreadGroup testclass="SetupThreadGroup" testname="Before"/><hashTree/>
<{kind} testclass="{kind}" testname="Shoppers" enabled="true">
<stringProp name="ThreadGroup.on_sample_error">stopthread</stringProp>
<stringProp name="ThreadGroup.num_threads">${{__P(threads)}}</stringProp></{kind}>
<hashTree><HTTPSamplerProxy testname="Open"/><hashTree/></hashTree>
</hashTree></hashTree></jmeterTestPlan>"""


@pytest.mark.parametrize(
    "kind", ["ThreadGroup", "OpenModelThreadGroup", "com.x.SteppingThreadGroup"]
)
def test_every_kind_of_load_becomes_one_user_once(kind: str) -> None:
    root = ElementTree.fromstring(once(PLAN.format(kind=kind), Path("/out/r.xml")))
    body = root.find("./hashTree/hashTree")
    assert body is not None
    before, _, group, inside, recorder, _ = body
    assert before.tag == "SetupThreadGroup"
    assert (group.tag, group.get("testname")) == ("ThreadGroup", "Shoppers")
    said = {item.get("name"): item.text for item in group.iter() if item.get("name")}
    assert said["ThreadGroup.num_threads"] == said["LoopController.loops"] == "1"
    assert said["ThreadGroup.scheduler"] == "false"
    # A plan that gives a user up after a failure means it.
    assert said["ThreadGroup.on_sample_error"] == "stopthread"
    assert inside[0].get("testname") == "Open"
    assert recorder.get("testclass") == "ResultCollector"
    assert recorder.findtext("stringProp[@name='filename']") == "/out/r.xml"
    # JMeter refuses an element without one.
    assert all(item.get("guiclass") for item in (group, recorder))
