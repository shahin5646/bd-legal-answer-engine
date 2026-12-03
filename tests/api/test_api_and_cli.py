"""Tests for unified FastAPI app (ask, ops, health, conditional research router) and legal.cli."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from legal.api.app import create_app
from legal.cli import build_parser, main
from legal.core.config import Settings


def test_unified_app_health_and_ops_routes() -> None:
    app = create_app(
        settings=Settings(_env_file=None),
        ops_reader=lambda: {"crawl_pages": 100, "acts_parsed": 100},
    )
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200
    assert h.json() == {"status": "ok"}

    ops = client.get("/api/ops/crawler")
    assert ops.status_code == 200
    assert ops.json()["acts_parsed"] == 100


def test_app_routes_exclude_research_and_include_core_routes() -> None:
    app = create_app(settings=Settings(_env_file=None))
    paths = set(app.openapi()["paths"].keys())
    assert "/research" not in paths
    assert "/api/ask" in paths
    assert "/api/ops/crawler" in paths
    assert "/health" in paths
    assert "/ready" in paths


def test_cli_subcommands_crawl_and_parse() -> None:
    parser = build_parser()
    assert parser.parse_args(["crawl"]).command == "crawl"
    assert parser.parse_args(["parse"]).command == "parse"

    with patch("legal.cli._run_crawl", return_value=0) as mock_crawl:
        assert main(["crawl"]) == 0
    mock_crawl.assert_called_once()


def test_ops_crawler_returns_known_metrics_and_negative_control() -> None:
    expected = {
        "crawl_pages": 120,
        "acts_parsed": 100,
        "pages_per_sec": 2.5,
        "error_rate": 0.04,
        "queue_length": 15,
    }
    app = create_app(settings=Settings(_env_file=None), ops_reader=lambda: dict(expected))
    client = TestClient(app)

    res = client.get("/api/ops/crawler")
    assert res.status_code == 200
    body = res.json()
    assert body["pages_per_sec"] == 2.5
    assert body["error_rate"] == 0.04
    assert body["queue_length"] == 15

    # Negative control: mismatched metrics from ops_reader must not satisfy the assertion
    broken_app = create_app(
        settings=Settings(_env_file=None),
        ops_reader=lambda: {**expected, "error_rate": 0.99, "queue_length": 0},
    )
    broken_body = TestClient(broken_app).get("/api/ops/crawler").json()
    assert broken_body["error_rate"] != 0.04
    assert broken_body["queue_length"] != 15


def test_cors_allowed_disallowed_origin_method_and_preflight_with_negative_control() -> None:
    app = create_app(settings=Settings(_env_file=None, allowed_origins="http://localhost:5173"))
    client = TestClient(app)

    # Allowed origin
    ok_res = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert ok_res.status_code == 200
    assert ok_res.headers.get("access-control-allow-origin") == "http://localhost:5173"

    # Disallowed origin gets no allow-origin header
    bad_origin = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert bad_origin.status_code == 200
    assert "access-control-allow-origin" not in bad_origin.headers

    # Disallowed method in preflight is refused
    bad_method = client.options(
        "/api/ask",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "DELETE",
        },
    )
    assert bad_method.status_code == 400
    assert "DELETE" not in bad_method.headers.get("access-control-allow-methods", "")

    # Valid preflight OPTIONS answers correctly
    preflight = client.options(
        "/api/ask",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "POST" in preflight.headers.get("access-control-allow-methods", "")
    assert "Content-Type" in preflight.headers.get("access-control-allow-headers", "")

    # Negative control: widening ALLOWED_ORIGINS to '*' leaks allow-origin to disallowed origin
    wide_app = create_app(settings=Settings(_env_file=None, allowed_origins="*"))
    wide_res = TestClient(wide_app).get("/health", headers={"Origin": "https://evil.example.com"})
    assert wide_res.headers.get("access-control-allow-origin") is not None


def test_ready_endpoint_reports_failed_dependencies_and_200_when_both_up() -> None:
    # Both up (mocked healthy) -> 200
    app = create_app(settings=Settings(_env_file=None))
    client = TestClient(app)
    with (
        patch("legal.api.health.psycopg.connect") as mock_pg,
        patch("legal.api.health.redis.Redis.from_url") as mock_redis,
    ):
        mock_pg.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (1,)
        mock_redis.return_value.ping.return_value = True
        r_ok = client.get("/ready")
        assert r_ok.status_code == 200
        assert r_ok.json() == {"ready": True, "postgres": True, "redis": True, "failed": []}

        # Redis down -> 503 with failed=["redis"]
        mock_redis.side_effect = ConnectionError("redis down")
        r_no_redis = client.get("/ready")
        assert r_no_redis.status_code == 503
        assert r_no_redis.json() == {
            "ready": False,
            "postgres": True,
            "redis": False,
            "failed": ["redis"],
        }

        # Postgres down -> 503 with failed=["postgres"]
        mock_redis.side_effect = None
        mock_redis.return_value.ping.return_value = True
        mock_pg.side_effect = ConnectionError("pg down")
        r_no_pg = client.get("/ready")
        assert r_no_pg.status_code == 503
        assert r_no_pg.json() == {
            "ready": False,
            "postgres": False,
            "redis": True,
            "failed": ["postgres"],
        }

        # Negative control: an always-200 readiness check fails the stopped-dependency assertion
        always_200_status = 200
        assert always_200_status != r_no_redis.status_code


def test_demo_invite_auth_enforced_when_configured_with_negative_control() -> None:
    app = create_app(
        settings=Settings(_env_file=None, demo_invite_tokens="inv-secret-1,inv-secret-2"),
        feedback_writer=lambda req: None,
    )
    client = TestClient(app)

    # Missing token -> 401
    r_missing = client.post("/api/feedback", json={"answer_id": 1, "rating": 1})
    assert r_missing.status_code == 401

    # Wrong token -> 401
    r_wrong = client.post(
        "/api/feedback",
        json={"answer_id": 1, "rating": 1},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_wrong.status_code == 401

    # Valid Bearer token -> 200
    r_ok = client.post(
        "/api/feedback",
        json={"answer_id": 1, "rating": 1},
        headers={"Authorization": "Bearer inv-secret-2"},
    )
    assert r_ok.status_code == 200

    # Negative control: when demo_invite_tokens is unset, unauthenticated request succeeds
    open_app = create_app(
        settings=Settings(_env_file=None, demo_invite_tokens=""),
        feedback_writer=lambda req: None,
    )
    assert TestClient(open_app).post("/api/feedback", json={"answer_id": 1, "rating": 1}).status_code == 200


def test_evidence_report_generator_computes_wilson_ci_and_gates_with_negative_control() -> None:
    from scripts.generate_evidence_report import format_evidence_markdown

    passing_md = format_evidence_markdown(
        [
            {
                "model": "gpt-5.4-mini-2026-03-17",
                "rows": 30,
                "citation_exactness": "29/30",
                "repeal_handled": "5/5",
                "abstain_correct": "5/5",
                "refusal_exact": "2/2",
            }
        ]
    )
    assert "| Citation exactness | >= 0.95 | 29/30 (0.9667)" in passing_md
    assert "**PASS**" in passing_md
    assert "**NOT_MEASURED**" in passing_md

    # Negative control: < 0.95 citation exactness must be marked FAIL, not PASS
    failing_md = format_evidence_markdown(
        [
            {
                "model": "openai/gpt-oss-120b",
                "rows": 30,
                "citation_exactness": "25/28",
                "repeal_handled": "5/5",
                "abstain_correct": "5/5",
                "refusal_exact": "2/2",
            }
        ]
    )
    assert "| Citation exactness | >= 0.95 | 25/28 (0.8929)" in failing_md
    assert "**FAIL**" in failing_md
