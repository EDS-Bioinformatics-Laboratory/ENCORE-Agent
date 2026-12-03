import io
import json
import os
import traceback
import unittest
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch

from encore_agent.agents.literature_agent import ActionSelectionError, _request_decision, choose_structured_decision


class FakeResponse(io.BytesIO):
    pass


def fake_opener(request, timeout):
    body = json.loads(request.data)

    assert body["tool_choice"] == "required"
    assert body["model"] == "openai/gpt-oss-120b"
    assert timeout == 30

    return FakeResponse(json.dumps({
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {
                "tool_calls": [{
                    "type": "function",
                    "function": {
                        "name": "finish",
                        "arguments": "{}"
                    }
                }]
            }
        }]
    }).encode("utf-8"))


class RequestTests(unittest.TestCase):
    @patch.dict(os.environ, {"NEBIUS_API_KEY": "fake-test-key"}, clear=True)
    def test_mock_request_uses_required_tool_choice(self):
        result = _request_decision(
            messages=[{"role": "user", "content": "Test"}],
            tools=[{
                "type": "function",
                "function": {
                    "name": "finish",
                    "description": "Finish investigation",
                    "parameters": {"type": "object", "properties": {}},
                },
            }],
            opener=fake_opener,
            timeout=30,
        )
        self.assertEqual(result["choices"][0]["message"]["tool_calls"][0]["function"]["name"],
                         "finish")

    def test_nebius_defaults_and_new_key_precedence(self):
        requests = []
        def opener(request, timeout):
            requests.append(request)
            return FakeResponse(b'{}')
        with patch.dict(os.environ, {"NEBIUS_API_KEY": "legacy-key"}, clear=True):
            _request_decision([], [], opener, 30)
        self.assertEqual(requests[-1].full_url, "https://api.tokenfactory.nebius.com/v1/chat/completions")
        self.assertEqual(requests[-1].get_header("Authorization"), "Bearer legacy-key")
        self.assertEqual(json.loads(requests[-1].data)["model"], "openai/gpt-oss-120b")
        with patch.dict(os.environ, {"NEBIUS_API_KEY": "legacy-key", "ENCORE_LLM_API_KEY": "new-key"}, clear=True):
            _request_decision([], [], opener, 30)
        self.assertEqual(requests[-1].get_header("Authorization"), "Bearer new-key")

    def test_custom_endpoint_and_model(self):
        requests = []
        def opener(request, timeout):
            requests.append(request)
            return FakeResponse(b'{}')
        env = {"NEBIUS_API_KEY": "legacy-key", "ENCORE_LLM_API_KEY": "custom-key",
               "ENCORE_LLM_BASE_URL": "https://provider.example/v1/", "ENCORE_LLM_MODEL": "vendor/model"}
        with patch.dict(os.environ, env, clear=True):
            _request_decision([], [], opener, 30)
        self.assertEqual(requests[0].full_url, "https://provider.example/v1/chat/completions")
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer custom-key")
        self.assertEqual(json.loads(requests[0].data)["model"], "vendor/model")

    def test_invalid_configuration_never_calls_provider(self):
        bad_configs = [
            {}, {"NEBIUS_API_KEY": "legacy", "ENCORE_LLM_BASE_URL": "https://provider.example/v1"},
            {"ENCORE_LLM_API_KEY": ""}, {"ENCORE_LLM_API_KEY": "bad\nkey"},
            {"ENCORE_LLM_API_KEY": "key", "ENCORE_LLM_MODEL": " "},
        ]
        for base in ("", "ftp://example.com/v1", "https://user:secret@example.com/v1",
                     "https://example.com/v1?token=secret", "https://example.com/v1?", "https://example.com:99999/v1",
                     "https://example.com/v1/chat/completions"):
            bad_configs.append({"ENCORE_LLM_API_KEY": "key", "ENCORE_LLM_BASE_URL": base})
        for env in bad_configs:
            with self.subTest(config=list(env)), patch.dict(os.environ, env, clear=True):
                opener = Mock()
                with self.assertRaises(ActionSelectionError) as error:
                    _request_decision([], [], opener, 30)
                opener.assert_not_called()
                self.assertNotIn("secret", str(error.exception))

    def test_provider_failures_do_not_expose_credentials(self):
        key = "sensitive-test-key"
        errors = [URLError(key), HTTPError("https://example.com", 401, key, {}, None)]
        for error in errors:
            with self.subTest(error=type(error).__name__), patch.dict(os.environ, {"ENCORE_LLM_API_KEY": key}, clear=True):
                with self.assertRaises(ActionSelectionError) as raised:
                    _request_decision([], [], Mock(side_effect=error), 30)
                self.assertNotIn(key, str(raised.exception))
        with patch.dict(os.environ, {"ENCORE_LLM_API_KEY": key}, clear=True):
            with self.assertRaisesRegex(ActionSelectionError, "Incompatible LLM response"):
                _request_decision([], [], Mock(return_value=FakeResponse(b'not json')), 30)
            payload = json.dumps({"usage": {"prompt_tokens": key}}).encode()
            with self.assertRaises(ActionSelectionError) as raised:
                _request_decision([], [], Mock(return_value=FakeResponse(payload)), 30)
            self.assertNotIn(key, str(raised.exception))

    def test_validation_errors_do_not_log_unsupported_field_contents(self):
        key = "sensitive-test-key"
        response = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
            "function": {"name": "finish", "arguments": json.dumps({"action": "finish", "arguments": {key: 1}})}}]}}]}
        events = []
        opener = Mock(side_effect=lambda request, timeout: FakeResponse(json.dumps(response).encode()))
        with patch.dict(os.environ, {"ENCORE_LLM_API_KEY": key}, clear=True):
            with self.assertRaises(ActionSelectionError) as raised:
                choose_structured_decision({"allowed_actions": {"finish": {}}}, opener=opener,
                                           telemetry_sink=events.append)
        self.assertNotIn(key, str(raised.exception))
        self.assertNotIn(key, "".join(traceback.format_exception(raised.exception)))
        self.assertNotIn(key, json.dumps(events))

    def test_custom_provider_preserves_structured_tool_selection(self):
        response = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
            "function": {"name": "finish", "arguments": json.dumps({"action": "finish", "arguments": {}})}}]}}]}
        requests = []
        def opener(request, timeout):
            requests.append(request)
            return FakeResponse(json.dumps(response).encode())
        env = {"ENCORE_LLM_API_KEY": "custom-key", "ENCORE_LLM_BASE_URL": "https://provider.example/v1",
               "ENCORE_LLM_MODEL": "vendor/model"}
        with patch.dict(os.environ, env, clear=True):
            result = choose_structured_decision({"allowed_actions": {"finish": {}}}, opener=opener)
        self.assertEqual(result["data"]["action"], "finish")
        self.assertEqual(json.loads(requests[0].data)["tool_choice"], "required")
