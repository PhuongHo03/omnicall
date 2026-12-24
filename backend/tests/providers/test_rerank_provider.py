from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk
from backend.transcript_rag.providers.rerank_provider import (
    LocalTranscriptRerankProvider,
    TranscriptRerankProviderError,
)

# Answers like the real runner, and puts its own process id first so a test can tell a restart.
RUNNER = """
import json, os, sys, time
for line in sys.stdin:
    request = json.loads(line)
    if request["query"] == "slow":
        time.sleep(30)
    if request["query"] == "crash":
        sys.exit("out of memory")
    if request["query"] == "garbage":
        print("not json", flush=True)
        continue
    ids = sorted((c["chunkId"] for c in request["chunks"]), reverse=True)
    print(json.dumps({"rankedChunkIds": [str(os.getpid()), *ids]}), flush=True)
"""


@pytest.fixture
def provider(tmp_path):
    runner = tmp_path / "runner.py"
    runner.write_text(RUNNER)
    return LocalTranscriptRerankProvider(
        SimpleNamespace(transcript_rag_rerank_timeout_seconds=5.0),
        command_template=f"{sys.executable} {runner}",
    )


def _candidates(*ids: str) -> list[RetrievedTranscriptChunk]:
    return [
        RetrievedTranscriptChunk(record=SimpleNamespace(chunk_id=i, text=i), score=0.0) for i in ids
    ]


def _process_id(provider) -> int:
    from backend.transcript_rag.providers import rerank_provider

    return rerank_provider._process_for(provider.command_template)._process.pid


def test_reorders_candidates_and_keeps_the_ones_the_model_left_out(provider):
    ranked = provider.rerank(query="q", candidates=_candidates("a", "b", "c"), output_k=2)

    assert [item.record.chunk_id for item in ranked] == ["c", "b"]
    assert provider.rerank(query="q", candidates=[], output_k=2) == []


def test_keeps_the_model_process_between_questions(provider):
    provider.rerank(query="first", candidates=_candidates("a"), output_k=1)
    first = _process_id(provider)
    provider.rerank(query="second", candidates=_candidates("a"), output_k=1)

    assert _process_id(provider) == first


@pytest.mark.parametrize("query", ["crash", "garbage"])
def test_reports_a_failed_runner_and_recovers(provider, query):
    with pytest.raises(TranscriptRerankProviderError):
        provider.rerank(query=query, candidates=_candidates("a"), output_k=1)

    assert provider.rerank(query="q", candidates=_candidates("a"), output_k=1)


def test_logs_why_the_runner_died(provider, caplog):
    with pytest.raises(TranscriptRerankProviderError):
        provider.rerank(query="crash", candidates=_candidates("a"), output_k=1)

    assert "out of memory" in caplog.text


def test_a_timeout_replaces_the_process_so_late_answers_are_never_mixed_up(provider):
    provider.settings.transcript_rag_rerank_timeout_seconds = 0.5
    with pytest.raises(TranscriptRerankProviderError, match="timed out"):
        provider.rerank(query="slow", candidates=_candidates("a"), output_k=1)

    provider.settings.transcript_rag_rerank_timeout_seconds = 5.0
    ranked = provider.rerank(query="q", candidates=_candidates("x", "y"), output_k=2)
    assert [item.record.chunk_id for item in ranked] == ["y", "x"]


def test_reports_a_command_that_cannot_start():
    provider = LocalTranscriptRerankProvider(
        SimpleNamespace(transcript_rag_rerank_timeout_seconds=1.0), command_template="/no/such/program"
    )
    with pytest.raises(TranscriptRerankProviderError, match="failed"):
        provider.rerank(query="q", candidates=_candidates("a"), output_k=1)
