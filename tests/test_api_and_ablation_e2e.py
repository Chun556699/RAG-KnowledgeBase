"""End-to-end API tests exercising the exact Vercel entrypoint `api/index.py`, SSE & Ablation."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.services.container import reset_container


def _load_vercel_app():
    entry = Path(__file__).resolve().parent.parent / "api" / "index.py"
    spec = importlib.util.spec_from_file_location("vercel_index_test", entry)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # Critical Vercel rule: must expose `app` and MUST NOT expose legacy `handler`
    assert hasattr(mod, "app")
    assert not hasattr(mod, "handler")
    return mod.app


def test_full_api_sse_feedback_flywheel_and_ablation(tmp_path: Path) -> None:
    os.environ["DATA_DIR"] = str(tmp_path / "e2e_data")
    reset_container(Settings(data_dir=str(tmp_path / "e2e_data"), auto_seed_demo=True))
    app = _load_vercel_app()

    with TestClient(app) as client:
        # 1. Health check warms up showcase seed
        h = client.get("/api/health")
        assert h.status_code == 200
        hdata = h.json()
        assert hdata["status"] == "ok"
        assert hdata["total_docs"] == 4

        kbs = client.get("/api/kbs").json()
        kb_id = kbs[0]["kb_id"]

        # 2. Stream SSE chat with exact error code query
        resp = client.post(
            "/api/chat/stream",
            json={
                "kb_id": kb_id,
                "query": "线上返回 ERR-5032 是什么原因，会触发什么降级策略？",
                "user_roles": ["public"],
            },
        )
        assert resp.status_code == 200
        events: list[tuple[str, dict]] = []
        for frame in resp.text.split("\n\n"):
            if not frame.strip():
                continue
            ev = ""
            data = ""
            for ln in frame.splitlines():
                if ln.startswith("event:"):
                    ev = ln[6:].strip()
                elif ln.startswith("data:"):
                    data = ln[5:].strip()
            if ev and data:
                events.append((ev, json.loads(data)))

        event_names = [e[0] for e in events]
        assert "session" in event_names
        assert "stage" in event_names
        assert "token" in event_names
        assert "final" in event_names
        assert "done" in event_names

        final_payload = next(p for name, p in events if name == "final")
        assert len(final_payload["citations"]) >= 1
        assert "[1]" in final_payload["rendered_text"]
        trace_id = final_payload["trace"]["trace_id"]

        # 3. Repeat identical query -> verify Epoch Semantic Cache hit!
        resp2 = client.post(
            "/api/chat/stream",
            json={
                "kb_id": kb_id,
                "query": "线上返回 ERR-5032 是什么原因，会触发什么降级策略？",
                "user_roles": ["public"],
            },
        )
        assert '"cache_hit": true' in resp2.text

        # 4. Badcase Feedback -> Promote to Evaluation Dataset flywheel
        before_cases = len(client.get(f"/api/kbs/{kb_id}/eval/cases").json())
        fb = client.post(
            "/api/chat/feedback",
            json={
                "trace_id": trace_id,
                "rating": "down",
                "reason_tag": "bad_ranking",
                "comment": "测试回流用例",
                "promote_to_eval": True,
                "expected_answer": "ERR-5032 超时回退 RRF",
            },
        )
        assert fb.status_code == 200
        promoted_id = fb.json()["promoted_case_id"]
        assert promoted_id is not None
        after_cases = len(client.get(f"/api/kbs/{kb_id}/eval/cases").json())
        assert after_cases == before_cases + 1

        # Clean up promoted test case before running canonical 10-case ablation
        client.delete(f"/api/eval/cases/{promoted_id}")

        # 5. Run 5-strategy Ablation Benchmark & verify Full VerityRAG beats Baseline
        ab = client.post("/api/eval/ablation", json={"kb_id": kb_id})
        assert ab.status_code == 200
        ab_data = ab.json()
        assert len(ab_data["profiles"]) == 5
        baseline = ab_data["profiles"][0]
        full = ab_data["profiles"][-1]
        assert full["recall_at_5"] > baseline["recall_at_5"]
        assert full["mrr_at_5"] > baseline["mrr_at_5"]
        assert full["refusal_accuracy"] >= baseline["refusal_accuracy"]
        assert "## VerityRAG 消融实验评测报告" in ab_data["markdown_report"]
