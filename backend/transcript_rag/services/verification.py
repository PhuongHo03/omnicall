from __future__ import annotations

import re

from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)


class TranscriptAnswerVerifier:
    def __init__(
        self,
        repository: TranscriptRAGRepository,
        *,
        meeting_id: str,
        owner_user_id: str,
    ) -> None:
        self.repository = repository
        self.meeting_id = meeting_id
        self.owner_user_id = owner_user_id

    def validate_payload(
        self,
        payload: dict,
        allowed: dict[str, object],
        quotable_text: dict[str, str] | None = None,
        quote_catalog: dict[str, tuple[str, str]] | None = None,
    ) -> tuple[str, ...]:
        errors: list[str] = []
        sentences = payload.get("sentences")
        if not isinstance(sentences, list) or not 1 <= len(sentences) <= 8:
            return ("sentences_required",)
        for sentence_index, sentence in enumerate(sentences):
            if not isinstance(sentence, dict):
                errors.append(f"sentence_{sentence_index}_invalid")
                continue
            text = sentence.get("text")
            evidence = sentence.get("evidence")
            if not isinstance(text, str) or not text.strip():
                errors.append(f"sentence_{sentence_index}_text_required")
            if not isinstance(evidence, list) or not 1 <= len(evidence) <= 6:
                errors.append(f"sentence_{sentence_index}_evidence_required")
                continue
            for evidence_index, item in enumerate(evidence):
                if not isinstance(item, dict):
                    errors.append(
                        f"sentence_{sentence_index}_evidence_{evidence_index}_invalid"
                    )
                    continue
                if quote_catalog is not None:
                    quote_id = item.get("quoteId")
                    selected = (
                        quote_catalog.get(quote_id)
                        if isinstance(quote_id, str)
                        else None
                    )
                    if selected is None:
                        errors.append(
                            f"sentence_{sentence_index}_evidence_"
                            f"{evidence_index}_unknown_quote"
                        )
                        continue
                    chunk_id, quote = selected
                    item["chunkId"] = chunk_id
                    item["quote"] = quote
                    continue
                chunk_id = item.get("chunkId")
                quote = item.get("quote")
                if not isinstance(chunk_id, str) or chunk_id not in allowed:
                    errors.append(
                        f"sentence_{sentence_index}_evidence_{evidence_index}_unknown_chunk"
                    )
                    continue
                if not isinstance(quote, str) or not quote.strip():
                    errors.append(
                        f"sentence_{sentence_index}_evidence_{evidence_index}_quote_required"
                    )
                    continue
                verbatim_quote = _find_verbatim(
                    (
                        quotable_text.get(chunk_id, "")
                        if quotable_text is not None
                        else allowed[chunk_id].text
                    ),
                    quote,
                )
                if verbatim_quote is None:
                    errors.append(
                        f"sentence_{sentence_index}_evidence_{evidence_index}_not_verbatim"
                    )
                else:
                    # Preserve a literal source span in the final citation even
                    # when the model changed only punctuation or whitespace.
                    item["quote"] = verbatim_quote
        return tuple(errors)
    def build_answer(self, payload: dict) -> str:
        return "\n".join(
            sentence["text"].strip()
            for sentence in payload["sentences"]
            if isinstance(sentence, dict)
            and isinstance(sentence.get("text"), str)
            and sentence["text"].strip()
        )

    def build_citations(
        self,
        payload: dict,
        allowed: dict[str, object],
    ) -> tuple[dict, ...]:
        output: list[dict] = []
        seen: set[tuple[str, str]] = set()
        for sentence in payload["sentences"]:
            for item in sentence["evidence"]:
                chunk_id = item["chunkId"]
                quote = item["quote"].strip()
                signature = (chunk_id, _normalize(quote))
                if signature in seen:
                    continue
                seen.add(signature)
                output.append(
                    self._citation(
                        allowed[chunk_id],
                        quote=quote,
                    )
                )
        return tuple(output)

    def _citation(self, record, *, quote: str) -> dict:
        segments = self.repository.list_segments_by_ids(
            meeting_id=self.meeting_id,
            owner_user_id=self.owner_user_id,
            segment_ids=list(record.segment_ids or []),
        )
        quote_normalized = _normalize(quote)
        matched = [
            segment
            for segment in segments
            if (
                quote_normalized in _normalize(segment.text)
                or (
                    len(_normalize(segment.text)) >= 8
                    and _normalize(segment.text) in quote_normalized
                )
            )
        ]
        selected = matched or segments
        start_values = [
            segment.start_ms
            for segment in selected
            if isinstance(segment.start_ms, int)
        ]
        end_values = [
            segment.end_ms
            for segment in selected
            if isinstance(segment.end_ms, int)
        ]
        return {
            "citation_id": f"transcript:{record.chunk_id}",
            "chunk_id": record.chunk_id,
            "segment_ids": [
                segment.segment_id for segment in selected
            ],
            "start_ms": min(start_values) if start_values else record.start_ms,
            "end_ms": max(end_values) if end_values else record.end_ms,
            "quote": quote[:1200],
        }


def attach_quote_catalog(
    evidence: list[dict],
) -> dict[str, tuple[str, str]]:
    catalog: dict[str, tuple[str, str]] = {}
    quote_number = 0
    for item in evidence:
        chunk_id = item.get("chunkId")
        text = item.get("text")
        if not isinstance(chunk_id, str) or not isinstance(text, str):
            continue
        quotes: list[dict[str, str]] = []
        for line in text.splitlines():
            quote = line.strip()
            if not quote:
                continue
            quote_number += 1
            quote_id = f"quote-{quote_number:04d}"
            catalog[quote_id] = (chunk_id, quote)
            quotes.append({"quoteId": quote_id, "text": quote})
        item["quotes"] = quotes
    return catalog


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _find_verbatim(source: str, quote: str) -> str | None:
    direct_start = source.casefold().find(quote.strip().casefold())
    if direct_start >= 0:
        return source[direct_start : direct_start + len(quote.strip())]

    source_tokens = list(re.finditer(r"\w+", source, flags=re.UNICODE))
    quote_tokens = [
        match.group(0).casefold()
        for match in re.finditer(r"\w+", quote, flags=re.UNICODE)
    ]
    if not quote_tokens:
        return None
    source_values = [match.group(0).casefold() for match in source_tokens]
    width = len(quote_tokens)
    for index in range(0, len(source_values) - width + 1):
        if source_values[index : index + width] != quote_tokens:
            continue
        return source[
            source_tokens[index].start() : source_tokens[index + width - 1].end()
        ]
    return None
