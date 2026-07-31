import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from backend.configs.settings import Settings
from backend.providers.llm import (
    LLMProviderError,
    LLMRequestConfig,
    OpenAIChatCompletionsLLMProvider,
    OpenAIResponsesLLMProvider,
    build_llm_provider,
)
from backend.providers.llm.transport import post_json
from backend.providers.llm.transport import (
    parse_json_content,
    parse_json_object_from_text,
)


class FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class RawHTTPResponse(FakeHTTPResponse):
    def __init__(self, payload: bytes) -> None:
        self.raw_payload = payload

    def read(self) -> bytes:
        return self.raw_payload


class LLMProviderTestCase(unittest.TestCase):
    def make_settings(self, **overrides) -> Settings:
        values = {
            "LLM_ENDPOINT_BASE_URL": "http://llm.internal",
            "LLM_ENDPOINT_PATH": "/v1/chat/completions",
            "LLM_ENDPOINT_MODEL": "private-model",
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    def test_provider_build_uses_only_configured_endpoint(self) -> None:
        provider = build_llm_provider(self.make_settings())

        self.assertIsInstance(provider, OpenAIChatCompletionsLLMProvider)
        self.assertEqual(provider.provider_name, "openai-chat-completions")
        self.assertEqual(provider.model_name, "private-model")
        self.assertFalse(hasattr(provider, "fallback"))

    def test_transport_retry_backoff_cannot_exceed_attempt_deadline(self) -> None:
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=TimeoutError("timed out"),
        ) as request:
            with self.assertRaises(LLMProviderError) as raised:
                post_json(
                    base_url="http://llm.internal",
                    path="/v1/chat/completions",
                    payload={"model": "test"},
                    timeout_seconds=0.01,
                    max_retries=1,
                    retry_backoff_seconds=1,
                )
        self.assertEqual(raised.exception.code, "llm_attempt_deadline_exhausted")
        self.assertEqual(request.call_count, 1)

    def test_transport_exposes_retryable_http_status_codes(self) -> None:
        for status in (429, 503):
            with self.subTest(status=status), patch(
                "backend.providers.llm.transport.urlopen",
                side_effect=HTTPError(
                    "http://llm.internal", status, "failed", None, None,
                ),
            ):
                with self.assertRaises(LLMProviderError) as raised:
                    post_json(
                        base_url="http://llm.internal",
                        path="/v1/chat/completions",
                        payload={"model": "test"},
                        timeout_seconds=1,
                        max_retries=0,
                        retry_backoff_seconds=0,
                    )
            self.assertEqual(raised.exception.code, f"llm_http_{status}")
            self.assertTrue(raised.exception.retryable)

    def test_transport_rejects_invalid_json_with_structured_code(self) -> None:
        with patch(
            "backend.providers.llm.transport.urlopen",
            return_value=RawHTTPResponse(b"not-json"),
        ):
            with self.assertRaises(LLMProviderError) as raised:
                post_json(
                    base_url="http://llm.internal",
                    path="/v1/chat/completions",
                    payload={"model": "test"},
                    timeout_seconds=1,
                    max_retries=0,
                    retry_backoff_seconds=0,
                )
        self.assertEqual(raised.exception.code, "llm_response_invalid_json")
        self.assertFalse(raised.exception.retryable)

    def test_content_parser_rejects_non_object_with_structured_code(self) -> None:
        with self.assertRaises(LLMProviderError) as raised:
            parse_json_content("[1, 2, 3]")

        self.assertEqual(raised.exception.code, "llm_content_not_object")
        self.assertFalse(raised.exception.retryable)

    def test_text_parser_recovers_last_complete_outer_json_object(self) -> None:
        content = (
            'Reasoning example: {"wrong":true}\n'
            'Final: {"result":{"ok":true}}'
        )

        self.assertEqual(
            parse_json_object_from_text(content),
            {"result": {"ok": True}},
        )

    def test_openai_compatible_provider_posts_and_parses_json(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": "{\"summary\":\"done\",\"items\":[1,2]}"
                            },
                        }
                    ]
                }
            )

        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="private-model",
                api_key="secret",
                timeout_seconds=12,
            )
        )

        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="meeting transcript",
            )

        self.assertEqual(result, {"summary": "done", "items": [1, 2]})
        self.assertEqual(
            captured["url"],
            "http://llm.internal/v1/chat/completions",
        )
        self.assertAlmostEqual(captured["timeout"], 12, delta=0.01)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(captured["body"]["model"], "private-model")
        self.assertEqual(
            captured["body"]["response_format"],
            {"type": "json_object"},
        )

    def test_openai_compatible_provider_forwards_temperature(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "{\"summary\":\"done\"}"},
                        }
                    ]
                }
            )

        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="private-model",
                timeout_seconds=12,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                temperature=0.5,
            )

        self.assertEqual(captured["body"]["temperature"], 0.5)

    def test_openai_compatible_provider_sends_json_schema(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "{\"ok\":true}"},
                        }
                    ]
                }
            )

        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="private-model",
                timeout_seconds=12,
            )
        )
        schema = {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        }
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                response_schema=schema,
            )

        self.assertEqual(result, {"ok": True})
        response_format = captured["body"]["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertEqual(response_format["json_schema"]["schema"], schema)

    def test_endpoint_uses_json_object_compatibility_retry(self) -> None:
        bodies = []

        def fake_urlopen(request, timeout):
            bodies.append(json.loads(request.data.decode("utf-8")))
            if len(bodies) == 1:
                raise HTTPError(
                    request.full_url,
                    400,
                    "json_schema unsupported",
                    None,
                    None,
                )
            return FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "{\"ok\":true}"},
                        }
                    ]
                }
            )

        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="private-model",
                timeout_seconds=12,
                max_retries=0,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                response_schema={"type": "object"},
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(bodies[0]["response_format"]["type"], "json_schema")
        self.assertEqual(
            bodies[1]["response_format"],
            {"type": "json_object"},
        )

    def test_responses_provider_uses_text_schema_and_parses_output_text(
        self,
    ) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeHTTPResponse(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "{\"ok\":true}",
                                }
                            ],
                        },
                    ],
                }
            )

        schema = {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        }
        provider = OpenAIResponsesLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                endpoint_path="/v1/responses",
                model="private-model",
                timeout_seconds=12,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                temperature=0.25,
                max_output_tokens=128,
                response_schema=schema,
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(captured["url"], "http://llm.internal/v1/responses")
        self.assertEqual(captured["body"]["instructions"].splitlines()[0], "return json")
        self.assertEqual(captured["body"]["input"], "hello")
        self.assertEqual(captured["body"]["temperature"], 0.25)
        self.assertEqual(captured["body"]["max_output_tokens"], 128)
        self.assertFalse(captured["body"]["store"])
        self.assertNotIn("tool_choice", captured["body"])
        self.assertNotIn("tools", captured["body"])
        response_format = captured["body"]["text"]["format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertEqual(response_format["name"], "omnicall_response")
        self.assertTrue(response_format["strict"])
        self.assertEqual(response_format["schema"], schema)
        self.assertEqual(provider.last_schema_mode, "json_schema")

    def test_responses_provider_parses_output_text_fallback(self) -> None:
        provider = OpenAIResponsesLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                endpoint_path="/v1/responses",
                model="private-model",
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            return_value=FakeHTTPResponse(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "{\"ok\":true}",
                                }
                            ],
                        }
                    ],
                }
            ),
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(provider.last_schema_mode, "json_object")

    def test_responses_provider_recovers_json_after_reasoning_text(self) -> None:
        provider = OpenAIResponsesLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                endpoint_path="/v1/responses",
                model="private-model",
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            return_value=FakeHTTPResponse(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": (
                                        "Reasoning with "
                                        '{"example":false}\n'
                                        '</think>\n{"ok":true}'
                                    ),
                                }
                            ],
                        }
                    ],
                }
            ),
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                response_schema={"type": "object"},
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(
            provider.last_schema_mode,
            "json_schema_text_recovery",
        )

    def test_responses_provider_falls_back_to_json_object(self) -> None:
        bodies: list[dict] = []

        def fake_urlopen(request, timeout):
            bodies.append(json.loads(request.data.decode("utf-8")))
            if len(bodies) == 1:
                raise HTTPError(
                    request.full_url,
                    400,
                    "unsupported json schema",
                    None,
                    None,
                )
            return FakeHTTPResponse(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "{\"ok\":true}",
                                }
                            ],
                        }
                    ],
                }
            )

        provider = OpenAIResponsesLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                endpoint_path="/v1/responses",
                model="private-model",
                max_retries=0,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="hello",
                response_schema={"type": "object"},
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(
            bodies[0]["text"]["format"]["type"],
            "json_schema",
        )
        self.assertEqual(
            bodies[1]["text"]["format"],
            {"type": "json_object"},
        )
        self.assertEqual(provider.last_schema_mode, "json_object_fallback")

    def test_responses_provider_classifies_incomplete_output(self) -> None:
        provider = OpenAIResponsesLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                endpoint_path="/v1/responses",
                model="private-model",
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            return_value=FakeHTTPResponse(
                {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "output": [],
                }
            ),
        ):
            with self.assertRaises(LLMProviderError) as raised:
                provider.generate_json(
                    system_prompt="return json",
                    user_prompt="hello",
                )

        self.assertEqual(raised.exception.code, "llm_output_exhausted")
        self.assertTrue(raised.exception.retryable)

    def test_settings_expose_one_endpoint_profile(self) -> None:
        settings = self.make_settings(LLM_ENDPOINT_API_KEY="")

        self.assertEqual(settings.llm_provider_priority, ("endpoint-primary",))
        self.assertEqual(
            [profile["model"] for profile in settings.llm_provider_profiles],
            ["private-model"],
        )
        self.assertEqual(build_llm_provider(settings).config.api_key, "")
        authenticated = build_llm_provider(
            self.make_settings(LLM_ENDPOINT_API_KEY="secret")
        )
        self.assertEqual(authenticated.config.api_key, "secret")

    def test_settings_default_empty_path_and_select_responses_adapter(self) -> None:
        defaulted = self.make_settings(LLM_ENDPOINT_PATH="")
        self.assertEqual(
            defaulted.llm_endpoint_path,
            "/v1/chat/completions",
        )
        self.assertEqual(
            defaulted.llm_provider_profiles[0]["endpointPath"],
            "/v1/chat/completions",
        )

        responses = build_llm_provider(
            self.make_settings(LLM_ENDPOINT_PATH="/v1/responses")
        )
        self.assertIsInstance(responses, OpenAIResponsesLLMProvider)
        self.assertEqual(responses.provider_name, "openai-responses")
        self.assertEqual(responses.config.endpoint_path, "/v1/responses")

    def test_settings_reject_unsupported_endpoint_path(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "Unsupported LLM_ENDPOINT_PATH: /v1/messages",
        ):
            self.make_settings(LLM_ENDPOINT_PATH="/v1/messages")

    def test_settings_reject_retired_endpoint_compatibility(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "LLM_ENDPOINT_COMPATIBILITY",
        ):
            self.make_settings(LLM_ENDPOINT_COMPATIBILITY="openai")

    def test_settings_reject_retired_reasoning_configuration(self) -> None:
        for key, value in (
            ("LLM_REASONING_MODE", "disabled"),
            ("LLM_ENDPOINT_REASONING_MODE", "disabled"),
            ("LLM_ENDPOINT_SUPPORTS_REASONING_CONTROL", True),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(
                ValueError,
                key,
            ):
                self.make_settings(**{key: value})

    def test_settings_require_origin_only_endpoint_base_url(self) -> None:
        with self.assertRaisesRegex(ValueError, "without a path"):
            self.make_settings(LLM_ENDPOINT_BASE_URL="http://llm.internal/v1")

        settings = self.make_settings(
            LLM_ENDPOINT_BASE_URL="https://llm.internal:8443/",
        )
        self.assertEqual(
            settings.llm_endpoint_base_url,
            "https://llm.internal:8443",
        )

    def test_content_null_at_length_is_output_exhausted(self) -> None:
        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="qwen",
                timeout_seconds=12,
            )
        )
        response = FakeHTTPResponse(
            {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": None},
                    }
                ]
            }
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            return_value=response,
        ):
            with self.assertRaises(LLMProviderError) as raised:
                provider.generate_json(
                    system_prompt="json",
                    user_prompt="hello",
                )

        self.assertEqual(raised.exception.code, "llm_output_exhausted")

    def test_openai_compatible_provider_retries_transient_failures(self) -> None:
        calls = {"count": 0}

        def flaky_urlopen(request, timeout):
            calls["count"] += 1
            if calls["count"] == 1:
                raise URLError("temporary outage")
            return FakeHTTPResponse(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": "{\"summary\":\"retried\"}"},
                        }
                    ]
                }
            )

        provider = OpenAIChatCompletionsLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal",
                model="private-model",
                timeout_seconds=12,
                max_retries=1,
                retry_backoff_seconds=0,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=flaky_urlopen,
        ):
            result = provider.generate_json(
                system_prompt="return json",
                user_prompt="meeting transcript",
            )

        self.assertEqual(result, {"summary": "retried"})
        self.assertEqual(calls["count"], 2)


if __name__ == "__main__":
    unittest.main()
