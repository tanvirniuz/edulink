import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent / ".env")
import os
import json
import time
import subprocess
import sounddevice as sd
import numpy as np
import scipy.io.wavfile as wav
import keyboard
from groq import Groq

# ------------------------------------------------------------------------------
# 1. INITIALIZATION & CLIENT CONFIGURATION
# ------------------------------------------------------------------------------
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
client = Groq(api_key=GROQ_API_KEY)

SAMPLE_RATE = 16000
TEMP_AUDIO = "temp_voice_input.wav"

def speak(text):
    """Speaks clearly at a natural pace using Windows SAPI5."""
    clean_text = text.replace('"', '').replace("'", "").replace("`", "").strip()
    if not clean_text:
        return
    print(f"\n🤖 EduLink: \"{clean_text}\"\n")
    ps_cmd = (
        f'powershell -Command "Add-Type -AssemblyName System.Speech; '
        f'$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
        f'$synth.Rate = -1; '
        f'$synth.Volume = 100; '
        f'$synth.Speak(\'{clean_text}\')"'
    )
    subprocess.run(ps_cmd, shell=True)

# ------------------------------------------------------------------------------
# 2. PUSH-TO-TALK AUDIO RECORDER
# ------------------------------------------------------------------------------
def record_push_to_talk():
    """Records high-fidelity audio while the Spacebar is held down."""
    audio_frames = []

    def audio_callback(indata, frames, time_info, status):
        audio_frames.append(indata.copy())

    print("\n👉 [HOLD SPACEBAR] to speak to EduLink...")
    keyboard.wait("space")

    print("🎙️ Listening... (Release Spacebar when finished)")
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16', callback=audio_callback):
        while keyboard.is_pressed("space"):
            time.sleep(0.05)

    print("⏳ Processing speech...")
    if not audio_frames:
        return None

    audio_data = np.concatenate(audio_frames, axis=0)
    wav.write(TEMP_AUDIO, SAMPLE_RATE, audio_data)
    return TEMP_AUDIO

# ------------------------------------------------------------------------------
# 3. GROQ TRANSCRIPTION (WHISPER) & INTELLIGENCE
# ------------------------------------------------------------------------------
def transcribe_speech(audio_file):
    """Sends recorded audio to Groq Whisper for instant transcription."""
    try:
        with open(audio_file, "rb") as f:
            transcription = client.audio.transcriptions.create(
                file=(audio_file, f.read()),
                model="whisper-large-v3",
                response_format="text",
                language="en"
            )
        return transcription.strip()
    except Exception as e:
        print("⚠️ Whisper transcription error:", e)
        return ""

def generate_ai_reply(user_text):
    """Passes user statement and classroom context to Groq LLM."""
    classroom_context = "Classroom lecture in progress."
    if os.path.exists("classroom_state.json"):
        try:
            with open("classroom_state.json", "r") as f:
                classroom_context = f.read()
        except Exception:
            pass

    prompt = (
        f"You are EduLink, a friendly, intelligent classroom AI assistant. "
        f"Classroom Context: {classroom_context}\n"
        f"Student said: \"{user_text}\"\n"
        f"Respond directly to the student in 1-2 natural, spoken sentences."
    )

    try:
        completion = client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=80,
            temperature=0.6
        )
        return completion.choices[0].message.content.strip()
    except Exception as e:
        print("⚠️ Groq LLM error:", e)
        return "I heard you, but I had trouble processing my response."

# ------------------------------------------------------------------------------
# 4. MAIN INTERACTIVE VOICE LOOP
# ------------------------------------------------------------------------------
speak("EduLink voice module online. Hold spacebar whenever you want to talk.")

while True:
    try:
        audio_file = record_push_to_talk()
        if audio_file:
            user_text = transcribe_speech(audio_file)
            if user_text:
                print(f"🗣️ You: \"{user_text}\"")
                reply = generate_ai_reply(user_text)
                speak(reply)
            else:
                print("⚠️ No audible speech detected.")
        time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n🛑 Voice system stopped.")
        break