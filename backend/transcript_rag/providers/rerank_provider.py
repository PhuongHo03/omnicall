from __future__ import annotations

import atexit
import json
import logging
import queue
import shlex
import subprocess
import tempfile
import threading
from typing import Protocol

from backend.configs.model_runtime import RERANK_COMMAND, RERANK_MODEL
from backend.configs.settings import Settings, get_settings
from backend.transcript_rag.dtos.contracts import RetrievedTranscriptChunk


logger = logging.getLogger(__name__)


class TranscriptRerankProviderError(RuntimeError):
    pass


class TranscriptRerankProvider(Protocol):
    provider_name: str
    model_name: str

    def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievedTranscriptChunk],
        output_k: int,
    ) -> list[RetrievedTranscriptChunk]:
        ...


class _RerankProcess:
    """A model runner that stays up between questions, so the model is loaded once and not per question."""

    def __init__(self, command: str) -> None:
        self._command = shlex.split(command)
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._errors = None
        self._answers: queue.Queue[str] = queue.Queue()

    def ask(self, request: str, *, timeout: float) -> str:
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                process = self._start()
            try:
                process.stdin.write(request + "\n")
                process.stdin.flush()
                answer = self._answers.get(timeout=timeout)
            except queue.Empty as exc:
                self._stop()
                raise TimeoutError from exc
            except OSError:
                self._stop()
                raise
            if not answer:
                reason = self._last_error()
                self._stop()
                raise OSError(f"Rerank process ended without an answer. {reason}".strip())
            return answer

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _start(self) -> subprocess.Popen:
        self._errors = tempfile.TemporaryFile()
        process = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._errors,
            text=True,
            encoding="utf-8",
        )
        answers: queue.Queue[str] = queue.Queue()
        threading.Thread(target=_forward_lines, args=(process.stdout, answers), daemon=True).start()
        self._process, self._answers = process, answers
        return process

    def _last_error(self) -> str:
        if self._errors is None:
            return ""
        end = self._errors.seek(0, 2)
        self._errors.seek(max(0, end - 2000))
        lines = self._errors.read().decode("utf-8", "replace").strip().splitlines()
        return lines[-1][:300] if lines else ""

    def _stop(self) -> None:
        if self._process is not None:
            self._process.kill()
            self._process.wait()
            self._process = None
        if self._errors is not None:
            self._errors.close()
            self._errors = None


def _forward_lines(stream, answers: queue.Queue[str]) -> None:
    for line in stream:
        answers.put(line)
    answers.put("")


_processes: dict[str, _RerankProcess] = {}
_processes_lock = threading.Lock()


def _process_for(command: str) -> _RerankProcess:
    with _processes_lock:
        if command not in _processes:
            _processes[command] = _RerankProcess(command)
            atexit.register(_processes[command].close)
        return _processes[command]


class LocalTranscriptRerankProvider:
    provider_name = "local-model-rerank"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        command_template: str = RERANK_COMMAND,
        model_name: str = RERANK_MODEL,
    ) -> None:
        self.settings = settings or get_settings()
        self.command_template = command_template
        self.model_name = model_name

    def rerank(
        self,
        *,
        query: str,
        candidates: list[RetrievedTranscriptChunk],
        output_k: int,
    ) -> list[RetrievedTranscriptChunk]:
        if not candidates:
            return []
        payload = {
            "model": self.model_name,
            "query": query,
            "chunks": [
                {
                    "chunkId": item.record.chunk_id,
                    "sourceType": "transcript",
                    "sectionType": "transcript.chunk",
                    "text": item.record.text,
                    "score": float(item.score),
                }
                for item in candidates
            ],
            "outputK": output_k,
        }
        try:
            answer = _process_for(self.command_template).ask(
                json.dumps(payload, ensure_ascii=False),
                timeout=self.settings.transcript_rag_rerank_timeout_seconds,
            )
        except TimeoutError as exc:
            raise TranscriptRerankProviderError("Transcript reranker timed out.") from exc
        except OSError as exc:
            logger.warning("Transcript reranker failed: %s", exc)
            raise TranscriptRerankProviderError("Transcript reranker failed.") from exc
        try:
            response = json.loads(answer)
        except json.JSONDecodeError as exc:
            raise TranscriptRerankProviderError(
                "Transcript reranker returned invalid JSON."
            ) from exc
        ranked_ids = response.get("rankedChunkIds")
        if not isinstance(ranked_ids, list):
            raise TranscriptRerankProviderError(
                "Transcript reranker did not return rankedChunkIds."
            )
        by_id = {item.record.chunk_id: item for item in candidates}
        ranked = [
            by_id[chunk_id]
            for chunk_id in ranked_ids
            if isinstance(chunk_id, str) and chunk_id in by_id
        ]
        seen = {item.record.chunk_id for item in ranked}
        ranked.extend(
            item for item in candidates if item.record.chunk_id not in seen
        )
        return ranked[:output_k]


def get_transcript_rerank_provider(
    settings: Settings | None = None,
) -> TranscriptRerankProvider:
    return LocalTranscriptRerankProvider(settings or get_settings())
