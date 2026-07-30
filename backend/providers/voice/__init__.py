"""Canonical voice provider adapters."""

from backend.providers.contracts.voice import (
    ASRProvider,
    AudioPreprocessingResult,
    AudioPreprocessor,
    DiarizationProvider,
    SpeechRegion,
    VADProvider,
)
from backend.providers.voice.provider import (
    LocalASRProvider,
    LocalAudioPreprocessor,
    LocalCommandDiarizationProvider,
    LocalVADProvider,
    _best_turn,
    _merge_diarization_payload,
    _segment_with_speaker,
    _voice_command_timeout,
    get_asr_provider,
    get_audio_preprocessor,
    get_diarization_provider,
    get_vad_provider,
)

__all__ = [
    "ASRProvider",
    "AudioPreprocessingResult",
    "AudioPreprocessor",
    "DiarizationProvider",
    "LocalASRProvider",
    "LocalAudioPreprocessor",
    "LocalCommandDiarizationProvider",
    "LocalVADProvider",
    "SpeechRegion",
    "VADProvider",
    "get_asr_provider",
    "get_audio_preprocessor",
    "get_diarization_provider",
    "get_vad_provider",
]
