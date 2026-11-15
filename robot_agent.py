import os
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent / ".env")
import os
import json
import time
import subprocess
import threading
import sounddevice as sd
import numpy as np
import scipy.io.wavfile as wav
import keyboard
from groq import Groq

# ==============================================================================
# 1. CLIENT & HARDWARE STATE CONFIGURATION
# ==============================================================================
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
client = Groq(api_key=GROQ_API_KEY)

MODEL_NAME = "llama-3.1-8b-instant"
SAMPLE_RATE = 16000
TEMP_AUDIO = "temp_voice_input.wav"
STATE_FILE = "classroom_state.json"

# Simulated Hardware Actuators (Can be mapped to ESP32 / Arduino / Serial)
SMART_DEVICES = {
    "light": False,
    "fan": False
}

def control_device(device_name: str, action: str):
    """Executes physical or virtual hardware commands."""
    dev = device_name.lower().strip()
    act = action.lower().strip()
    
    if dev in SMART_DEVICES:
        if act in ["on", "activate", "turn on"]:
            SMART_DEVICES[dev] = True
            print(f"💡 [HARDWARE ACTION] {dev.upper()} turned ON!")
            return f"The {dev} has been turned on."
        elif act in ["off", "deactivate", "turn off"]:
            SMART_DEVICES[dev] = False
            print(f"💡 [HARDWARE ACTION] {dev.upper()} turned OFF!")
            return f"The {dev} has been turned off."
    return f"Device {device_name} is unknown or action {action} is invalid."

# Tool schema for Groq function calling
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "control_device",
            "description": "Turn on or turn off physical classroom devices such as lights or fans.",
            "parameters": {
                "type": "object",
                "properties": {
                    "device_name": {
                        "type": "string",
                        "description": "The name of the device, e.g. 'light' or 'fan'."
                    },
                    "action": {
                        "type": "string",
                        "enum": ["on", "off"],
                        "description": "Whether to turn the device 'on' or 'off'."
                    }
                },
                "required": ["device_name", "action"]
            }
        }
    }
]

# ==============================================================================
# 2. AUDIO OUTPUT (SAPI5 SPEECH)
# ==============================================================================
is_speaking = False
speech_lock = threading.Lock()

def speak(text):
    """Outputs clear audio without overlapping."""
    global is_speaking
    if not text or not text.strip():
        return
        
    def _run_tts():
        global is_speaking
        with speech_lock:
            is_speaking = True
            clean_text = text.replace('"', '').replace("'", "").replace("`", "").strip()
            print(f"\n🤖 EduLink: \"{clean_text}\"\n")
            ps_cmd = (
                f'powershell -Command "Add-Type -AssemblyName System.Speech; '
                f'$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
                f'$synth.Rate = -1; '
                f'$synth.Volume = 100; '
                f'$synth.Speak(\'{clean_text}\')"'
            )
            subprocess.run(ps_cmd, shell=True)
            time.sleep(0.3)
            is_speaking = False

    threading.Thread(target=_run_tts, daemon=True).start()

# ==============================================================================
# 3. HIGH-SPEED VOICE TRANSCRIPTION (GROQ WHISPER)
# ==============================================================================
def record_speech_while_held():
    """Captures microphone audio while Spacebar is pressed."""
    frames = []

    def callback(indata, frame_count, time_info, status):
        frames.append(indata.copy())

    print("\n👉 [HOLD SPACEBAR] to speak to EduLink (ask a question or issue a command)...")
    keyboard.wait("space")

    print("🎙️ Listening... (Release Spacebar when done speaking)")
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16', callback=callback):
        while keyboard.is_pressed("space"):
            time.sleep(0.04)

    print("⏳ Processing voice input...")
    if not frames:
        return None

    audio = np.concatenate(frames, axis=0)
    wav.write(TEMP_AUDIO, SAMPLE_RATE, audio)
    return TEMP_AUDIO

def transcribe_audio(audio_path):
    """Transcribes audio using Whisper Large v3 on Groq in under 300ms."""
    try:
        with open(audio_path, "rb") as f:
            res = client.audio.transcriptions.create(
                file=(audio_path, f.read()),
                model="whisper-large-v3",
                response_format="text",
                language="en"
            )
        return res.strip()
    except Exception as e:
        print("⚠️ Transcription error:", e)
        return ""

# ==============================================================================
# 4. TWO-WAY CONVERSATIONAL & ACTION ENGINE
# ==============================================================================
def process_voice_query(user_text):
    """Runs Groq with tool calling to control devices or chat."""
    # Read vision state to give the agent situational awareness
    context = "Normal classroom session."
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                context = f.read()
        except Exception:
            pass

    messages = [
        {
            "role": "system",
            "content": (
                "You are EduLink, an interactive classroom assistant and smart controller. "
                "You have access to a tool to turn lights and fans on or off. "
                "If the user asks to control an appliance, call the tool. "
                "Otherwise, answer their question directly, helpfully, and concisely in 1-2 spoken sentences."
            )
        },
        {
            "role": "user",
            "content": f"Vision Context: {context}\nStudent says: \"{user_text}\""
        }
    ]

    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            temperature=0.6,
            max_tokens=100
        )
        msg = response.choices[0].message

        # Check if the AI decided to execute a device command
        if msg.tool_calls:
            for tool_call in msg.tool_calls:
                fn_name = tool_call.function.name
                fn_args = json.loads(tool_call.function.arguments)
                if fn_name == "control_device":
                    result = control_device(fn_args.get("device_name"), fn_args.get("action"))
                    speak(result)
                    return

        if msg.content:
            speak(msg.content.strip())

    except Exception as e:
        print("⚠️ Groq reasoning error:", e)
        speak("I heard your request, but I encountered an issue executing it.")

# ==============================================================================
# 5. VOICE INPUT LISTENER (THREAD 1)
# ==============================================================================
def voice_listener_loop():
    while True:
        try:
            audio_path = record_speech_while_held()
            if audio_path:
                text = transcribe_audio(audio_path)
                if text:
                    print(f"🗣️ You said: \"{text}\"")
                    process_voice_query(text)
                else:
                    print("🤫 No audible speech detected.")
            time.sleep(0.2)
        except Exception as e:
            time.sleep(0.5)

threading.Thread(target=voice_listener_loop, daemon=True).start()

# ==============================================================================
# 6. VISUAL OBSERVATION MONITOR (THREAD 2) - WITH COOLDOWN
# ==============================================================================
last_spoken_time = {}
ALERT_COOLDOWN_SECONDS = 12.0  # Prevents repeating alerts constantly

speak("EduLink voice and smart control assistant is now active.")

print("\n🚀 EduLink Ready!")
print("📌 Hold [SPACEBAR] at any time to talk, ask questions, or toggle devices.")
print("👀 Watching classroom_state.json for visual behavior...\n")

while True:
    try:
        now = time.time()
        if os.path.exists(STATE_FILE) and not is_speaking:
            with open(STATE_FILE, "r") as f:
                state = json.load(f)

            for student_name, data in state.items():
                if student_name == "Unknown":
                    continue

                activity = data.get("activity", "Attentive")
                is_distracted = ("Phone" in activity) or ("Sleepy" in activity)
                last_time = last_spoken_time.get(student_name, 0)

                # Only alert if student is distracted AND cooldown has expired
                if is_distracted and (now - last_time > ALERT_COOLDOWN_SECONDS):
                    last_spoken_time[student_name] = now
                    print(f"\n⚡ Visual Notification: {student_name} -> {activity}")
                    if "Phone" in activity:
                        speak(f"{student_name}, please put away your mobile phone and focus on the screen.")
                    elif "Sleepy" in activity:
                        speak(f"{student_name}, please sit up straight and stay awake.")

        time.sleep(0.5)

    except KeyboardInterrupt:
        print("\n🛑 EduLink Assistant stopped.")
        break
    except Exception:
        time.sleep(0.5)