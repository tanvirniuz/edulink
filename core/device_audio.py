"""Windows speech synthesis to raw mono 16 kHz PCM16 for the ESP32."""
import os
import subprocess
import tempfile
import wave


def speech_pcm(text):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'speech.wav')
        script = '''Add-Type -AssemblyName System.Speech;
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo -ArgumentList 16000,([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen),([System.Speech.AudioFormat.AudioChannel]::Mono);
try { $s.SetOutputToWaveFile($env:EDULINK_WAV,$f); $s.Speak($env:EDULINK_TEXT) } finally { $s.Dispose() }
'''
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                       env=dict(os.environ, EDULINK_WAV=path, EDULINK_TEXT=text[:1000]),
                       check=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        with wave.open(path, 'rb') as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (16000, 1, 2):
                raise ValueError('Unexpected speech format')
            return audio.readframes(audio.getnframes())
