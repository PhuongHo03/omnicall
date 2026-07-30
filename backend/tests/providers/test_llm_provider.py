import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from backend.configs.settings import Settings
from backend.providers.llm import (
    LLMProviderError,
    LLMRequestConfig,
    OpenAICompatibleLLMProvider,
    build_llm_provider,
)
from backend.providers.llm.transport import post_json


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
            "LLM_ENDPOINT_BASE_URL": "http://llm.internal/v1",
            "LLM_ENDPOINT_MODEL": "private-model",
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    def test_provider_build_uses_only_configured_endpoint(self) -> None:
        provider = build_llm_provider(self.make_settings())

        self.assertIsInstance(provider, OpenAICompatibleLLMProvider)
        self.assertEqual(provider.model_name, "private-model")
        self.assertFalse(hasattr(provider, "fallback"))

    def test_transport_retry_backoff_cannot_exceed_attempt_deadline(self) -> None:
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=TimeoutError("timed out"),
        ) as request:
            with self.assertRaises(LLMProviderError) as raised:
                post_json(
                    base_url="http://llm.internal/v1",
                    path="chat/completions",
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
                    "http://llm.internal/v1", status, "failed", None, None,
                ),
            ):
                with self.assertRaises(LLMProviderError) as raised:
                    post_json(
                        base_url="http://llm.internal/v1",
                        path="chat/completions",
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
                    base_url="http://llm.internal/v1",
                    path="chat/completions",
                    payload={"model": "test"},
                    timeout_seconds=1,
                    max_retries=0,
                    retry_backoff_seconds=0,
                )
        self.assertEqual(raised.exception.code, "llm_response_invalid_json")
        self.assertFalse(raised.exception.retryable)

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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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

    def test_openai_compatible_provider_disables_qwen_thinking(self) -> None:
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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
                model="qwen",
                timeout_seconds=12,
                supports_reasoning_control=True,
            )
        )
        with patch(
            "backend.providers.llm.transport.urlopen",
            side_effect=fake_urlopen,
        ):
            provider.generate_json(system_prompt="json", user_prompt="hello")

        self.assertEqual(
            captured["body"]["chat_template_kwargs"],
            {"enable_thinking": False},
        )

    def test_content_null_at_length_is_output_exhausted(self) -> None:
        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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

        provider = OpenAICompatibleLLMProvider(
            LLMRequestConfig(
                base_url="http://llm.internal/v1",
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
