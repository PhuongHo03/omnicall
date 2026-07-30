from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from backend.configs.settings import Settings, get_settings
from backend.transcript_rag.configs.settings import TranscriptRAGSettings


class TranscriptVectorProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class TranscriptVectorHit:
    chunk_id: str
    score: float


class TranscriptVectorProvider(Protocol):
    enabled: bool
    provider_name: str

    def upsert(self, *, meeting_id: str, chunks: list) -> dict:
        ...

    def search(
        self, *, meeting_id: str, query_vector: list[float], limit: int
    ) -> list[TranscriptVectorHit]:
        ...

    def delete_meeting(self, *, meeting_id: str) -> dict:
        ...


class NoopTranscriptVectorProvider:
    enabled = False
    provider_name = "postgres-lexical-only"

    def upsert(self, *, meeting_id: str, chunks: list) -> dict:
        return {
            "provider": self.provider_name,
            "status": "unavailable",
            "chunkCount": len(chunks),
        }

    def search(
        self, *, meeting_id: str, query_vector: list[float], limit: int
    ) -> list[TranscriptVectorHit]:
        return []

    def delete_meeting(self, *, meeting_id: str) -> dict:
        return {"provider": self.provider_name, "status": "unavailable"}


class MilvusTranscriptVectorProvider:
    enabled = True
    provider_name = "milvus-transcript-rest"

    def __init__(
        self,
        settings: Settings | None = None,
        transcript_settings: TranscriptRAGSettings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.transcript_settings = transcript_settings or TranscriptRAGSettings.from_app_settings(
            self.settings
        )
        self.collection_name = self.transcript_settings.collection_name
        self.dimensions = self.settings.embedding_dimensions
        self.base_url = f"http://{self.settings.milvus_host}:{self.settings.milvus_port}"
        self._collection_ready = False

    def upsert(self, *, meeting_id: str, chunks: list) -> dict:
        self._ensure_collection()
        self._post(
            "v2/vectordb/entities/delete",
            {
                "collectionName": self.collection_name,
                "filter": self._meeting_filter(meeting_id),
            },
        )
        entities = [
            {
                "id": f"{meeting_id}:{chunk.chunk_id}",
                "embedding": chunk.embedding,
                "meeting_id": meeting_id,
                "chunk_id": chunk.chunk_id,
                "generation": chunk.generation,
            }
            for chunk in chunks
            if isinstance(chunk.embedding, list)
        ]
        if entities:
            self._post(
                "v2/vectordb/entities/insert",
                {"collectionName": self.collection_name, "data": entities},
            )
            self._post(
                "v2/vectordb/collections/load",
                {"collectionName": self.collection_name},
            )
        return {
            "provider": self.provider_name,
            "status": "ready",
            "chunkCount": len(entities),
        }

    def search(
        self, *, meeting_id: str, query_vector: list[float], limit: int
    ) -> list[TranscriptVectorHit]:
        if len(query_vector) != self.dimensions:
            raise TranscriptVectorProviderError(
                "Query vector dimension does not match transcript collection."
            )
        self._ensure_collection()
        response = self._post(
            "v2/vectordb/entities/search",
            {
                "collectionName": self.collection_name,
                "data": [query_vector],
                "annsField": "embedding",
                "filter": self._meeting_filter(meeting_id),
                "limit": limit,
                "outputFields": ["chunk_id"],
                "searchParams": {"metricType": "COSINE", "params": {}},
            },
        )
        return [
            TranscriptVectorHit(
                chunk_id=item["chunk_id"],
                score=float(item.get("distance", 0.0)),
            )
            for item in response.get("data", [])
            if isinstance(item.get("chunk_id"), str)
        ]

    def delete_meeting(self, *, meeting_id: str) -> dict:
        self._ensure_collection()
        self._post(
            "v2/vectordb/entities/delete",
            {
                "collectionName": self.collection_name,
                "filter": self._meeting_filter(meeting_id),
            },
        )
        return {"provider": self.provider_name, "status": "deleted"}

    def _ensure_collection(self) -> None:
        if self._collection_ready:
            return
        response = self._post(
            "v2/vectordb/collections/has",
            {"collectionName": self.collection_name},
        )
        exists = bool(response.get("data", {}).get("has", False))
        if exists and not self._collection_matches():
            self._post(
                "v2/vectordb/collections/drop",
                {"collectionName": self.collection_name},
            )
            exists = False
        if not exists:
            self._post(
                "v2/vectordb/collections/create",
                {
                    "collectionName": self.collection_name,
                    "schema": {
                        "autoID": False,
                        "enableDynamicField": False,
                        "fields": [
                            _varchar_field("id", 360, primary=True),
                            {
                                "fieldName": "embedding",
                                "dataType": "FloatVector",
                                "elementTypeParams": {"dim": self.dimensions},
                            },
                            _varchar_field("meeting_id", 80),
                            _varchar_field("chunk_id", 180),
                            _varchar_field("generation", 120),
                        ],
                    },
                    "indexParams": [
                        {
                            "fieldName": "embedding",
                            "indexName": "embedding",
                            "metricType": "COSINE",
                            "params": {"index_type": "AUTOINDEX"},
                        }
                    ],
                },
            )
        self._post(
            "v2/vectordb/collections/load",
            {"collectionName": self.collection_name},
        )
        self._collection_ready = True

    def _collection_matches(self) -> bool:
        response = self._post(
            "v2/vectordb/collections/describe",
            {"collectionName": self.collection_name},
        )
        fields = response.get("data", {}).get("fields", [])
        names = {field.get("name") for field in fields}
        if not {"meeting_id", "chunk_id", "generation", "embedding"}.issubset(names):
            return False
        for field in fields:
            if field.get("name") != "embedding":
                continue
            for param in field.get("params", []):
                if param.get("key") == "dim":
                    try:
                        return int(param.get("value")) == self.dimensions
                    except (TypeError, ValueError):
                        return False
        return False

    def _post(self, path: str, payload: dict) -> dict:
        request = Request(
            urljoin(_trailing_slash(self.base_url), path),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Request-Timeout": "5"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                body = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise TranscriptVectorProviderError(
                f"Milvus transcript request failed: HTTP {exc.code}"
            ) from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise TranscriptVectorProviderError(
                f"Milvus transcript request failed: {exc}"
            ) from exc
        if body.get("code") not in {0, 200, None}:
            raise TranscriptVectorProviderError(
                f"Milvus transcript request failed: {body.get('message') or body}"
            )
        return body

    @staticmethod
    def _meeting_filter(meeting_id: str) -> str:
        safe = meeting_id.replace("\\", "\\\\").replace('"', '\\"')
        return f'meeting_id == "{safe}"'


def get_transcript_vector_provider(
    settings: Settings | None = None,
    transcript_settings: TranscriptRAGSettings | None = None,
) -> TranscriptVectorProvider:
    resolved = settings or get_settings()
    if resolved.transcript_rag_vector_provider.strip().casefold() == "milvus":
        return MilvusTranscriptVectorProvider(resolved, transcript_settings)
    return NoopTranscriptVectorProvider()


def _varchar_field(name: str, max_length: int, *, primary: bool = False) -> dict:
    field = {
        "fieldName": name,
        "dataType": "VarChar",
        "elementTypeParams": {"max_length": max_length},
    }
    if primary:
        field["isPrimary"] = True
    return field


def _trailing_slash(value: str) -> str:
    return value if value.endswith("/") else f"{value}/"
