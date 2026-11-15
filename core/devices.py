"""
Device control for EduLink.

The LLM's output is untrusted input. Here every call is checked against a hard
whitelist in code, and anything else is ignored. Keep the physical side
low-voltage while prototyping (LEDs, small fan on a proper driver). Never switch
mains power through a relay you have not isolated and rated correctly.
"""

import json

ALLOWED = {
    "light": {"on", "off"},
    "fan": {"on", "off"},
}

TOOLS = [{
    "type": "function",
    "function": {
        "name": "control_device",
        "description": "Turn a classroom device on or off. Use only when the user clearly asks.",
        "parameters": {
            "type": "object",
            "properties": {
                "device_name": {"type": "string", "enum": sorted(ALLOWED)},
                "action": {"type": "string", "enum": ["on", "off"]},
            },
            "required": ["device_name", "action"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "control_led",
        "description": "Turn one EduLink ESP32 LED or all five LEDs on or off when explicitly asked.",
        "parameters": {
            "type": "object",
            "properties": {
                "led": {
                    "type": "string",
                    "enum": ["all", "red", "yellow", "green", "blue", "orange"],
                },
                "action": {"type": "string", "enum": ["on", "off"]},
            },
            "required": ["led", "action"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "play_tune",
        "description": "Play one of the built-in EduLink tunes on the ESP32 speaker when explicitly asked.",
        "parameters": {
            "type": "object",
            "properties": {
                "tune": {
                    "type": "string",
                    "enum": ["twinkle_twinkle", "ode_to_joy", "mary_had_a_little_lamb"],
                },
            },
            "required": ["tune"],
        },
    },
}]

device_state = {name: "off" for name in ALLOWED}


def _send_to_hardware(device, action):
    """Replace the body with your ESP32 call, e.g. requests.get(f"http://<esp32-ip>/{device}/{action}", timeout=2)
    or an MQTT publish. Return True on success."""
    print(f"[DEVICE] {device} -> {action}")
    return True


def control_device(device_name, action):
    device = str(device_name).strip().lower()
    act = str(action).strip().lower()
    if device not in ALLOWED or act not in ALLOWED[device]:
        return "I can't do that."
    try:
        ok = _send_to_hardware(device, act)
    except Exception as e:
        print("[DEVICE] error:", e)
        ok = False
    if not ok:
        return f"I couldn't reach the {device}."
    device_state[device] = act
    return f"The {device} is now {act}."


def execute_tool_call(name, raw_arguments):
    """Safely run one tool call from the model. Returns a short spoken result."""
    if name != "control_device":
        return "I can't do that."
    try:
        args = json.loads(raw_arguments) if isinstance(raw_arguments, str) else dict(raw_arguments)
        return control_device(args.get("device_name", ""), args.get("action", ""))
    except Exception:
        return "I didn't understand that command."
