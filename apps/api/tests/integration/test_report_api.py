import httpx
import pytest

pytestmark = pytest.mark.integration


def test_the_report_has_the_numbers_the_api_has(
    viewer_client: httpx.Client, completed_run: str
) -> None:
    path = f"/api/v1/runs/{completed_run}/report"
    page = viewer_client.get(path)
    assert page.status_code == 200, page.text
    assert page.headers["content-type"].startswith("text/html")
    assert "attachment" in page.headers["content-disposition"]
    measured = viewer_client.get(f"/api/v1/runs/{completed_run}/metrics").json()
    for item in [*measured["transactions"], measured["overall"]]:
        assert item["transaction"] in page.text
        assert f"<td>{item['p95']}</td>" in page.text
        assert f"<td>{item['count']:,}</td>" in page.text

    pdf = viewer_client.get(path, params={"format": "pdf"}, timeout=60)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-disposition"].endswith('.pdf"')


def test_another_kind_or_another_run_is_refused(
    admin_client: httpx.Client, completed_run: str
) -> None:
    path = f"/api/v1/runs/{completed_run}/report"
    assert admin_client.get(path, params={"format": "docx"}).status_code == 422
    nobody = "00000000-0000-0000-0000-000000000001"
    assert admin_client.get(f"/api/v1/runs/{nobody}/report").status_code == 404
    assert httpx.get(admin_client.base_url.join(path)).status_code == 401
