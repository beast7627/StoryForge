import asyncio

import httpx
import pytest

from app.api import research
from app.core.config import settings
from app.database.models import ResearchSession


@pytest.mark.parametrize("responses,expected_model", [
    ([200], "gemini-3.5-flash-lite"),
    ([404, 200], "gemini-3.1-flash-lite"),
    ([429, 200], "gemini-3.1-flash-lite"),
    ([503, 200], "gemini-3.1-flash-lite"),
    ([403], None),
])
def test_gemini_fallback(monkeypatch, responses, expected_model):
    calls = []
    monkeypatch.setattr(settings, "gemini_api_key", "fixture-key")
    monkeypatch.setattr(settings, "gemini_research_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "gemini_research_fallback_model", "gemini-3.1-flash-lite")

    def handle(request):
        calls.append(request.url.path.split("/")[-1].split(":")[0])
        assert request.headers["x-goog-api-key"] == "fixture-key"
        assert not request.url.query
        status = responses[len(calls) - 1]
        return httpx.Response(status, json=(
            {"candidates": [{"content": {"parts": [{"text": '{"ideas":[{"title":"Test"}]}'}]}}]}
            if status == 200 else {"error": {"message": "Test API error"}}
        ))

    client = httpx.AsyncClient
    monkeypatch.setattr(research.httpx, "AsyncClient",
                        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    session = ResearchSession(topic="Test", research_depth="quick", idea_count=1,
                              source_urls="[]", requested_video_types="[]")
    if expected_model:
        report = asyncio.run(research.request_research_report(session))
        assert report["model_used"] == expected_model
    else:
        with pytest.raises(RuntimeError, match="Test API error"):
            asyncio.run(research.request_research_report(session))
    assert calls == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"][:len(responses)]
