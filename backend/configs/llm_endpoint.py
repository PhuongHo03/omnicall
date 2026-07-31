"""Supported external generative LLM endpoint contracts."""

CHAT_COMPLETIONS_PATH = "/v1/chat/completions"
RESPONSES_PATH = "/v1/responses"
DEFAULT_LLM_ENDPOINT_PATH = CHAT_COMPLETIONS_PATH
SUPPORTED_LLM_ENDPOINT_PATHS = frozenset(
    {
        CHAT_COMPLETIONS_PATH,
        RESPONSES_PATH,
    }
)
