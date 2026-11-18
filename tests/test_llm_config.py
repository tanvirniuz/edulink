import os
import types
import unittest
from unittest.mock import patch

from core.llm import LLMClient, LLMUnavailable


class LLMConfigTest(unittest.TestCase):
    def test_openai_key_configures_openai_provider_first(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch("core.llm.OpenAI") as openai:
                client = LLMClient()

        self.assertEqual(client.providers[0][0], "openai")
        self.assertEqual(client.providers[0][2], ["gpt-5.6-luna"])
        openai.assert_called_once_with(
            api_key="test-key", timeout=15.0, max_retries=0)

    def test_custom_openai_model_list(self):
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "test-key",
            "OPENAI_MODELS": "gpt-5.6-luna,gpt-6-luna",
        }, clear=True):
            with patch("core.llm.OpenAI"):
                client = LLMClient()

        self.assertEqual(client.providers[0][2], ["gpt-5.6-luna", "gpt-6-luna"])

    def test_chat_uses_configured_openai_model(self):
        response_message = object()
        response = types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=response_message)])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch("core.llm.OpenAI") as openai:
                openai.return_value.chat.completions.create.return_value = response
                client = LLMClient()
                message, provider = client.chat([{"role": "user", "content": "Hello"}])

        self.assertIs(message, response_message)
        self.assertEqual(provider, "openai/gpt-5.6-luna")
        openai.return_value.chat.completions.create.assert_called_once_with(
            model="gpt-5.6-luna",
            messages=[{"role": "user", "content": "Hello"}],
            temperature=0.4,
            max_completion_tokens=400,
            reasoning_effort="none",
        )

    def test_openai_key_is_not_required_when_other_provider_is_configured(self):
        with patch.dict(os.environ, {"OLLAMA_MODEL": "llama3.2:3b"}, clear=True):
            with patch("core.llm.OpenAI"):
                client = LLMClient()

        self.assertEqual([provider[0] for provider in client.providers], ["ollama"])

    def test_existing_groq_provider_keeps_its_request_parameters(self):
        response_message = object()
        response = types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=response_message)])
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=True):
            with patch("core.llm.OpenAI") as openai:
                openai.return_value.chat.completions.create.return_value = response
                client = LLMClient()
                message, provider = client.chat([{"role": "user", "content": "Hello"}])

        self.assertIs(message, response_message)
        self.assertEqual(provider, "groq/openai/gpt-oss-20b")
        call = openai.return_value.chat.completions.create.call_args
        self.assertEqual(call.kwargs["max_tokens"], 400)
        self.assertEqual(call.kwargs['reasoning_effort'], 'low')

    def test_cooldown_keeps_original_failure_and_retry_time(self):
        import httpx
        import openai as sdk
        request = httpx.Request('POST','https://api.groq.com/openai/v1/chat/completions')
        response = httpx.Response(400,request=request)
        failure = sdk.BadRequestError('sensitive provider text must not be shown',response=response,
                                      body={'code':'invalid_request_error'})
        with patch.dict(os.environ,{'GROQ_API_KEY':'test-key','GROQ_MODELS':'openai/gpt-oss-20b'},clear=True), patch('core.llm.OpenAI') as factory:
            factory.return_value.chat.completions.create.side_effect=failure
            client=LLMClient(verbose=False)
            with self.assertRaisesRegex(LLMUnavailable,'HTTP 400'):client.chat([])
            with self.assertRaises(LLMUnavailable) as caught:client.chat([])
            self.assertIn('retry in',str(caught.exception))
            self.assertIn('HTTP 400',str(caught.exception))
            self.assertNotIn('sensitive provider text',str(caught.exception))
            self.assertEqual(factory.return_value.chat.completions.create.call_count,1)

    def test_groq_json_generation_failure_gets_only_one_retry(self):
        import httpx
        import openai as sdk
        request=httpx.Request('POST','https://api.groq.com/openai/v1/chat/completions')
        failure=sdk.BadRequestError('invalid generated JSON',response=httpx.Response(400,request=request),
                                   body={'code':'json_validate_failed'})
        result=types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content='{}'))])
        with patch.dict(os.environ,{'GROQ_API_KEY':'test-key','GROQ_MODELS':'openai/gpt-oss-20b'},clear=True), patch('core.llm.OpenAI') as factory:
            factory.return_value.chat.completions.create.side_effect=[failure,result]
            client=LLMClient(verbose=False)
            message,_=client.chat([],json_mode=True)
            self.assertEqual(message.content,'{}')
            self.assertEqual(factory.return_value.chat.completions.create.call_count,2)
            factory.return_value.chat.completions.create.reset_mock(side_effect=True)
            factory.return_value.chat.completions.create.side_effect=failure
            with self.assertRaises(LLMUnavailable):client.chat([],json_mode=True)
            self.assertEqual(factory.return_value.chat.completions.create.call_count,2)

    def test_transcribe_uses_openai_for_recorded_board_audio(self):
        response = types.SimpleNamespace(text="recognized speech")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch("core.llm.OpenAI") as openai:
                openai.return_value.audio.transcriptions.create.return_value = response
                from core.llm import transcribe
                text = transcribe(__file__, verbose=False)

        self.assertEqual(text, "recognized speech")
        call = openai.return_value.audio.transcriptions.create.call_args
        self.assertEqual(call.kwargs["model"], "gpt-transcribe")
        self.assertTrue(call.kwargs["file"].closed)

    def test_missing_provider_reports_configuration_help(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(LLMUnavailable, "OPENAI_API_KEY"):
                LLMClient()


if __name__ == "__main__":
    unittest.main()
