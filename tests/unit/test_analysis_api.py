"""Analysis API contract and authorization checks with a synthetic imported report."""

from sqlalchemy import select

from backend.app.db.models import MetricResultRow
from tests.unit.test_analysis_service import seed
from tests.unit.test_api import _csrf, _make_client, _register_and_login


def test_analysis_api(tmp_path):
    client, app, engine = _make_client(tmp_path)
    try:
        assert client.get("/api/v1/analysis-runs").status_code == 401
        with app.state.session_factory() as db:
            seed(db, tmp_path)
        _register_and_login(client, "analysis-admin@example.test")
        payload = {"peer_period_end": "2025-03-31", "idempotency_key": "test"}
        assert client.post("/api/v1/analysis-runs", json=payload).status_code == 403
        response = client.post(
            "/api/v1/analysis-runs", json=payload, headers=_csrf(client)
        )
        assert response.status_code == 201, response.text
        info = response.json()
        assert info["status"] == "completed" and "snapshot" not in info
        run = info["id"]
        base = f"/api/v1/analysis-runs/{run}"
        assert (
            client.post(
                "/api/v1/analysis-runs", json=payload, headers=_csrf(client)
            ).json()["id"]
            == run
        )
        assert (
            client.post(
                "/api/v1/analysis-runs",
                json=payload | {"scope": "standalone"},
                headers=_csrf(client),
            ).status_code
            == 409
        )
        for endpoint in (
            "statements",
            "validations",
            "ratios",
            "working-capital",
            "cash-flow",
            "trends",
            "financial-risk-warnings",
            "data-quality-warnings",
            "peer-comparisons",
        ):
            page = client.get(f"{base}/{endpoint}", params={"limit": 1})
            assert page.status_code == 200, (endpoint, page.text)
            assert len(page.json()["items"]) <= 1
        validations = client.get(
            f"{base}/validations", params={"metric_code": "BS-001"}
        ).json()
        assert validations["total"] == 1
        result = validations["items"][0]
        assert result["result"]["status"] == "PASS"
        assert result["result"]["actual"] == "1000000000"
        evidence = client.get(
            f"{base}/source-evidence",
            params={"observation_id": result["result"]["input_observation_ids"][0]},
        )
        assert evidence.status_code == 200
        assert evidence.json()["entries"][0]["evidence"]["source"]["page"] == 1
        assert ":" not in evidence.json()["entries"][0]["evidence"]["document_path"]
        assert (
            client.get(f"{base}/calculations/{result['id']}").json()["result"]
            == result["result"]
        )
        ratio = client.get(
            f"{base}/ratios", params={"metric_code": "current_ratio"}
        ).json()["items"][0]
        with app.state.session_factory() as db:
            persisted = db.scalar(
                select(MetricResultRow).where(
                    MetricResultRow.metric_code == "current_ratio"
                )
            )
            assert ratio["result"] == persisted.payload_json
        _register_and_login(client, "analysis-viewer@example.test")
        assert client.get(base).status_code == 200
        assert (
            client.post(
                "/api/v1/analysis-runs", json=payload, headers=_csrf(client)
            ).status_code
            == 403
        )
    finally:
        client.close()
        engine.dispose()
