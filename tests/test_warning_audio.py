"""Warnings follow the same individual device route as question audio."""
import unittest
from unittest.mock import Mock

from core.voice import VoiceAgent, ALERTS, WARN_SECONDS


class WarningAudioTest(unittest.TestCase):
    def agent(self, device):
        agent = VoiceAgent.__new__(VoiceAgent)
        agent.hub = Mock()
        agent.hub.dev_for.return_value = device
        agent._attendance_tick = Mock()
        agent._log = Mock()
        agent._device_say = Mock()
        agent.speak = Mock()
        agent.warn = {}
        agent.last_alert = {}
        agent.pending = None
        agent.is_speaking = False
        return agent

    def test_connected_warning_uses_device_once_with_light_and_vibration(self):
        agent = self.agent('dev1')
        observation = {'Ana': {'activity': 'Looking Away'}}
        agent._device_step(100, observation)
        agent.hub.send.assert_called_once_with('dev1', 'warn', WARN_SECONDS)
        agent._device_say.assert_called_once_with('dev1', ALERTS['away'].format(name='Ana'))
        agent.speak.assert_not_called()
        agent._device_step(101, observation)
        agent._device_say.assert_called_once()

    def test_offline_student_warning_uses_laptop_fallback(self):
        import time
        agent = self.agent(None)
        agent._expire_pending = Mock()
        agent._read_state = Mock(return_value={'Ana': {
            'activity': 'Looking Away', 'timestamp': time.time()}})
        agent.scheduler = None
        agent.alert_unknown = False
        agent._monitor_step_unlocked()
        agent.speak.assert_called_once_with(ALERTS['away'].format(name='Ana'))
        agent._device_say.assert_not_called()

    def test_warning_is_not_sent_to_another_students_device(self):
        agent = self.agent(None)
        agent._device_step(100, {'Ben': {'activity': 'Looking Away'}})
        agent.hub.send.assert_not_called()
        agent._device_say.assert_not_called()
