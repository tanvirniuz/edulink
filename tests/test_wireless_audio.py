"""Stage 3 polling hub tests: no camera, microphone, credentials or network AI."""
import io
import threading
import unittest
import urllib.error
import urllib.request
import wave
from types import SimpleNamespace
from unittest.mock import patch

from core.device_hub import DeviceHub


def wav_bytes(rate=16000):
    out = io.BytesIO()
    with wave.open(out, 'wb') as a:
        a.setnchannels(1)
        a.setsampwidth(2)
        a.setframerate(rate)
        a.writeframes(b'\0\0' * 8000)
    return out.getvalue()


class WirelessAudioTest(unittest.TestCase):
    def setUp(self):
        self.hub = DeviceHub(0, {'dev1': 'Ana'})
        self.hub.start()
        self.url = 'http://127.0.0.1:' + str(self.hub.server.server_port)

    def tearDown(self):
        self.hub.stop()
        self.hub.server.server_close()

    def post(self, body, dev='dev1'):
        req = urllib.request.Request(self.url + '/dev/audio?id=' + dev,
                                     data=body, headers={'Content-Type': 'audio/wav'})
        return urllib.request.urlopen(req, timeout=3)

    def test_upload_validation_and_busy(self):
        received = []
        self.hub.on_audio = lambda dev, body: received.append((dev, body)) or True
        body = wav_bytes()
        with self.post(body) as response:
            self.assertEqual(response.status, 202)
        self.assertEqual(received, [('dev1', body)])
        for bad, dev, code in [(b'x' * 2000, 'dev1', 400),
                                (wav_bytes(8000), 'dev1', 400),
                                (body, 'unknown', 404)]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.post(bad, dev)
            self.assertEqual(error.exception.code, code)
        request = urllib.request.Request(self.url + '/dev/audio?id=dev1', data=b'',
                                          headers={'Content-Length': str(1024 * 1024 + 1)})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        self.assertEqual(error.exception.code, 413)
        self.hub.on_audio = lambda *args: False
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post(body)
        self.assertEqual(error.exception.code, 409)

    def test_speech_routing_and_expiry(self):
        pcm = b'\x01\0' * 16000
        with patch('core.device_audio.speech_pcm', return_value=pcm):
            self.assertEqual(self.hub.say('dev1', 'Hello Ana'), 1)
        with urllib.request.urlopen(self.url + '/dev/poll?id=dev1') as r:
            command = r.read().decode()
        self.assertTrue(command.startswith('play|0|'))
        token = command.split('|')[2]
        path = self.url + '/dev/speech?token=' + token
        with urllib.request.urlopen(path + '&id=dev1') as r:
            self.assertEqual(r.read(), pcm)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(path + '&id=dev2')
        self.hub.audio[token] = ('dev1', pcm, 0)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(path + '&id=dev1')

    def test_raw_audio_playback_is_queued_for_device(self):
        pcm = b'\x01\0' * 16000
        self.assertEqual(self.hub.play_pcm('dev1', pcm), 1)
        command = self.hub.devices['dev1']['queue'].pop()
        self.assertTrue(command.startswith('play|0|'))
        token = command.split('|')[2]
        self.assertEqual(self.hub.audio[token][1], pcm)

    def test_hardware_voice_tools_are_whitelisted_and_routed(self):
        from core.voice import VoiceAgent
        from core.music import melody_pcm

        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = self.hub
        response = agent._execute_hardware_tool(
            'control_led', '{"led":"green","action":"on"}', 'dev1')
        self.assertEqual(response, 'Turning the green light on.')
        self.assertEqual(self.hub.devices['dev1']['queue'].pop(), 'led|0|green:on')

        response = agent._execute_hardware_tool(
            'control_led', '{"led":"unknown","action":"on"}', 'dev1')
        self.assertEqual(response, 'I can control the five EduLink lights.')
        self.assertEqual(self.hub.devices['dev1']['queue'], [])

        with patch.object(self.hub, 'play_pcm', wraps=self.hub.play_pcm) as play:
            response = agent._execute_hardware_tool(
                'play_tune', '{"tune":"twinkle_twinkle"}', 'dev1')
        self.assertEqual(response, 'Playing Twinkle Twinkle.')
        play.assert_called_once_with('dev1', melody_pcm('twinkle_twinkle'))

    def test_chat_voice_command_dispatches_led_tool(self):
        from core.voice import VoiceAgent

        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = self.hub
        agent.history = []
        agent._topic = lambda: 'test topic'
        agent._log = lambda *args: None
        call = SimpleNamespace(function=SimpleNamespace(
            name='control_led', arguments='{"led":"green","action":"on"}'))
        agent.llm = SimpleNamespace(chat=lambda *args, **kwargs: (
            SimpleNamespace(tool_calls=[call], content=''), 'test/model'))

        reply = agent._chat_reply('Turn on the green light', dev='dev1')
        self.assertEqual(reply, 'Turning the green light on.')
        self.assertEqual(self.hub.devices['dev1']['queue'].pop(), 'led|0|green:on')

        call = SimpleNamespace(function=SimpleNamespace(
            name='play_tune', arguments='{"tune":"ode_to_joy"}'))
        agent.llm = SimpleNamespace(chat=lambda *args, **kwargs: (
            SimpleNamespace(tool_calls=[call], content=''), 'test/model'))
        with patch.object(self.hub, 'play_pcm', return_value=8.0) as play:
            reply = agent._chat_reply('Play another music', dev='dev1')
        self.assertEqual(reply, 'Playing Ode to Joy.')
        play.assert_called_once()

    def test_chat_prompt_answers_new_questions_without_forcing_lesson_topic(self):
        from core.voice import VoiceAgent

        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = None
        agent.history = []
        agent._topic = lambda: 'Photosynthesis for grade 7'
        agent._log = lambda *args: None
        captured = {}
        def chat(messages, **kwargs):
            captured['messages'] = messages
            return SimpleNamespace(tool_calls=None, content='The sky looks blue because air scatters blue light.'), 'test/model'
        agent.llm = SimpleNamespace(chat=chat)

        reply = agent._chat_reply('Why does the sky look blue?')

        self.assertIn('Why does the sky look blue?', captured['messages'][-1]['content'])
        self.assertIn('Answer the student\'s current question directly', captured['messages'][0]['content'])
        self.assertIn('Use the lesson topic only when it is relevant', captured['messages'][0]['content'])
        self.assertNotIn('steer back to the lesson', captured['messages'][0]['content'])
        self.assertEqual(reply, 'The sky looks blue because air scatters blue light.')

    def test_built_in_tunes_render_pcm16(self):
        from core.music import melody_pcm
        for tune in ('twinkle_twinkle', 'ode_to_joy', 'mary_had_a_little_lamb'):
            pcm = melody_pcm(tune)
            self.assertGreater(len(pcm), 32000)
            self.assertEqual(len(pcm) % 2, 0)
        with self.assertRaises(ValueError):
            melody_pcm('unknown_song')

    def test_device_reply_does_not_use_laptop_speaker(self):
        from core.voice import VoiceAgent
        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = self.hub
        agent.pending = None
        agent._show = lambda *args: None
        agent._chat_reply = lambda text, dev=None: 'Hello student'
        agent.speak = lambda *args, **kwargs: self.fail('Laptop speaker used')
        with patch.object(self.hub, 'say', return_value=1) as say:
            agent._handle_utterance('Hello', speaker='Ana', dev='dev1')
        say.assert_called_once_with('dev1', 'Hello student')

    def test_audio_worker_transcribes_and_releases_busy_lock(self):
        from core.voice import VoiceAgent
        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = self.hub
        agent._device_work = threading.Lock()
        finished = threading.Event()
        def handle(*args, **kwargs):
            finished.set()
        agent._handle_utterance = handle
        with patch('core.voice.transcribe', return_value='My answer'):
            self.assertTrue(agent.receive_device_audio('dev1', wav_bytes()))
            self.assertTrue(finished.wait(3))
            self.assertTrue(agent._device_work.acquire(timeout=3))
            agent._device_work.release()

    def test_audio_worker_reports_failure_and_recovers(self):
        from core.voice import VoiceAgent
        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = self.hub
        agent._device_work = threading.Lock()
        done = threading.Event()
        def fail(path):
            done.set()
            raise RuntimeError('test transcription failure')
        with patch('core.voice.transcribe', side_effect=fail):
            self.assertTrue(agent.receive_device_audio('dev1', wav_bytes()))
            self.assertTrue(done.wait(3))
            self.assertTrue(agent._device_work.acquire(timeout=3))
            agent._device_work.release()
        self.assertTrue(any('Processing failed' in msg for msg in self.hub.devices['dev1']['queue']))


if __name__ == '__main__':
    unittest.main()
