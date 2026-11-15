import unittest

from core.voice import VoiceAgent


class HubState:
    def __init__(self, connected):
        self.connected = connected

    def any_connected(self):
        return self.connected


class LocalAudioFallbackTest(unittest.TestCase):
    def _agent(self, hub):
        agent = object.__new__(VoiceAgent)
        agent.hub = hub
        return agent

    def test_local_microphone_is_available_without_device_hub(self):
        self.assertFalse(self._agent(None)._device_controls_mic())

    def test_configured_but_offline_device_does_not_disable_local_microphone(self):
        self.assertFalse(self._agent(HubState(False))._device_controls_mic())

    def test_connected_device_owns_microphone(self):
        self.assertTrue(self._agent(HubState(True))._device_controls_mic())


if __name__ == "__main__":
    unittest.main()
