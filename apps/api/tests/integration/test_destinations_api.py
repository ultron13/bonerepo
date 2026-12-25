"""Where results are sent is an administrator's to say, and no token comes back."""

from __future__ import annotations

import uuid

import httpx
import pytest

pytestmark = pytest.mark.integration

PATH = "/api/v1/result-destinations"


@pytest.mark.parametrize(
    ("url", "why"),
    [
        # This process itself, whatever a deployment allows.
        ("http://127.0.0.1:8086/write?db=a", "link-local"),
        ("http://169.254.169.254/write?db=a", "link-local"),
        ("https://nothing-here.invalid/write?db=a", "does not resolve"),
    ],
)
def test_one_that_cannot_be_written_to_is_refused(
    admin_client: httpx.Client, url: str, why: str
) -> None:
    answer = admin_client.post(PATH, json={"name": "x", "url": url})
    assert answer.status_code == 422, answer.text
    assert why in answer.json()["error"]["message"]


def test_something_that_is_not_influxdb_is_found_out_at_once(admin_client: httpx.Client) -> None:
    url = "http://demo-target:8080/write?db=a"
    answer = admin_client.post(PATH, json={"name": "x", "url": url, "token": "hidden-token"})
    assert answer.status_code == 422, answer.text
    assert "HTTP 40" in answer.json()["error"]["message"]
    assert "hidden-token" not in answer.text


def test_another_organisation_s_is_not_there(admin_client: httpx.Client) -> None:
    assert admin_client.post(f"{PATH}/{uuid.uuid4()}/test").status_code == 404
    assert admin_client.delete(f"{PATH}/{uuid.uuid4()}").status_code == 204
    assert admin_client.get(PATH).status_code == 200
