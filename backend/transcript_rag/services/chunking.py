from __future__ import annotations

from dataclasses import replace

from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.dtos.contracts import TranscriptChunkDraft


class TranscriptChunkingService:
    """Deterministic speaker-turn chunking with bounded segment overlap."""

    def __init__(self, settings: TranscriptRAGSettings) -> None:
        self.settings = settings

    def build(
        self,
        *,
        meeting_title: str,
        segments: list,
        language: str | None,
    ) -> list[TranscriptChunkDraft]:
        usable = [
            segment
            for segment in segments
            if str(getattr(segment, "text", "") or "").strip()
        ]
        if not usable:
            return []
        groups: list[list] = []
        current: list = []
        current_tokens = 0
        for segment in usable:
            segment_tokens = _segment_tokens(segment)
            if current and current_tokens + segment_tokens > self.settings.target_tokens:
                groups.append(list(current))
                overlap = (
                    current[-self.settings.overlap_segments :]
                    if self.settings.overlap_segments
                    else []
                )
                current = list(overlap)
                current_tokens = sum(_segment_tokens(item) for item in current)
            if (
                current
                and current_tokens + segment_tokens > self.settings.hard_limit_tokens
            ):
                current = []
                current_tokens = 0
            current.append(segment)
            current_tokens += segment_tokens
        if current:
            if not groups or [getattr(item, "id", None) for item in groups[-1]] != [
                getattr(item, "id", None) for item in current
            ]:
                groups.append(list(current))

        chunks = [
            self._make_chunk(
                meeting_title=meeting_title,
                language=language,
                sequence_no=sequence_no,
                segments=group,
            )
            for sequence_no, group in enumerate(groups, start=1)
        ]
        output: list[TranscriptChunkDraft] = []
        for index, chunk in enumerate(chunks):
            output.append(
                replace(
                    chunk,
                    previous_chunk_id=chunks[index - 1].chunk_id if index > 0 else None,
                    next_chunk_id=(
                        chunks[index + 1].chunk_id
                        if index + 1 < len(chunks)
                        else None
                    ),
                )
            )
        return output

    def _make_chunk(
        self,
        *,
        meeting_title: str,
        language: str | None,
        sequence_no: int,
        segments: list,
    ) -> TranscriptChunkDraft:
        chunk_id = f"transcript-chunk-{sequence_no:05d}"
        speaker_names = tuple(
            dict.fromkeys(
                str(getattr(segment, "speaker", "") or "Unknown")
                for segment in segments
            )
        )
        lines = [
            (
                f"[{_format_time(getattr(segment, 'start_ms', None))}] "
                f"{getattr(segment, 'speaker', None) or 'Unknown'}: "
                f"{str(getattr(segment, 'text', '') or '').strip()}"
            )
            for segment in segments
        ]
        text = "\n".join(lines)
        start_values = [
            int(segment.start_ms)
            for segment in segments
            if isinstance(getattr(segment, "start_ms", None), int)
        ]
        end_values = [
            int(segment.end_ms)
            for segment in segments
            if isinstance(getattr(segment, "end_ms", None), int)
        ]
        header = "\n".join(
            item
            for item in (
                f"Meeting: {meeting_title.strip()}" if meeting_title.strip() else "",
                f"Language: {language}" if language else "",
                (
                    f"Time: {_format_time(min(start_values))}"
                    f"–{_format_time(max(end_values))}"
                    if start_values and end_values
                    else ""
                ),
                f"Speakers: {', '.join(speaker_names)}",
            )
            if item
        )
        return TranscriptChunkDraft(
            chunk_id=chunk_id,
            sequence_no=sequence_no,
            text=text,
            retrieval_text=f"{header}\n\n{text}" if header else text,
            segment_ids=tuple(
                str(getattr(segment, "id", "") or "")
                for segment in segments
                if getattr(segment, "id", None)
            ),
            speaker_names=speaker_names,
            start_ms=min(start_values) if start_values else None,
            end_ms=max(end_values) if end_values else None,
            token_count=sum(_segment_tokens(segment) for segment in segments),
        )


def _segment_tokens(segment) -> int:
    text = (
        f"{getattr(segment, 'speaker', '') or ''} "
        f"{getattr(segment, 'text', '') or ''}"
    ).strip()
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


def _format_time(value: int | None) -> str:
    if not isinstance(value, int) or value < 0:
        return "00:00"
    total_seconds = value // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return (
        f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        if hours
        else f"{minutes:02d}:{seconds:02d}"
    )
