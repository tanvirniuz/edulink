"""Short built-in melodies rendered as mono PCM16 for the EduLink speaker."""
import math

SAMPLE_RATE = 16000
BEAT_SECONDS = 0.34
_FREQUENCIES = {
    "C4": 261.63, "D4": 293.66, "E4": 329.63, "F4": 349.23,
    "G4": 392.00, "A4": 440.00, "B4": 493.88, "C5": 523.25,
    "D5": 587.33, "E5": 659.25,
}

_TUNES = {
    "twinkle_twinkle": (
        [("C4", 1), ("C4", 1), ("G4", 1), ("G4", 1), ("A4", 1), ("A4", 1), ("G4", 2),
         ("F4", 1), ("F4", 1), ("E4", 1), ("E4", 1), ("D4", 1), ("D4", 1), ("C4", 2),
         ("G4", 1), ("G4", 1), ("F4", 1), ("F4", 1), ("E4", 1), ("E4", 1), ("D4", 2),
         ("G4", 1), ("G4", 1), ("F4", 1), ("F4", 1), ("E4", 1), ("E4", 1), ("D4", 2),
         ("C4", 1), ("C4", 1), ("G4", 1), ("G4", 1), ("A4", 1), ("A4", 1), ("G4", 2),
         ("F4", 1), ("F4", 1), ("E4", 1), ("E4", 1), ("D4", 1), ("D4", 1), ("C4", 2)],
        "Twinkle Twinkle",
    ),
    "ode_to_joy": (
        [("E4", 1), ("E4", 1), ("F4", 1), ("G4", 1), ("G4", 1), ("F4", 1), ("E4", 1),
         ("D4", 1), ("C4", 1), ("C4", 1), ("D4", 1), ("E4", 1), ("E4", 1.5),
         ("D4", 0.5), ("D4", 2), ("E4", 1), ("E4", 1), ("F4", 1), ("G4", 1),
         ("G4", 1), ("F4", 1), ("E4", 1), ("D4", 1), ("C4", 1), ("C4", 1),
         ("D4", 1), ("E4", 1), ("D4", 1.5), ("C4", 0.5), ("C4", 2)],
        "Ode to Joy",
    ),
    "mary_had_a_little_lamb": (
        [("E4", 1), ("D4", 1), ("C4", 1), ("D4", 1), ("E4", 1), ("E4", 1), ("E4", 2),
         ("D4", 1), ("D4", 1), ("D4", 2), ("E4", 1), ("G4", 1), ("G4", 2),
         ("E4", 1), ("D4", 1), ("C4", 1), ("D4", 1), ("E4", 1), ("E4", 1), ("E4", 1),
         ("E4", 1), ("D4", 1), ("D4", 1), ("E4", 1), ("D4", 1), ("C4", 2)],
        "Mary Had a Little Lamb",
    ),
}


def tune_name(name):
    """Return a display name for a supported tune or raise ValueError."""
    try:
        return _TUNES[name][1]
    except (KeyError, TypeError):
        raise ValueError(f"Unknown built-in tune: {name}") from None


def melody_pcm(name):
    """Render a supported tune as 16 kHz mono signed PCM16."""
    try:
        notes = _TUNES[name][0]
    except (KeyError, TypeError):
        raise ValueError(f"Unknown built-in tune: {name}") from None

    pcm = bytearray()
    for note, beats in notes:
        count = int(SAMPLE_RATE * BEAT_SECONDS * beats)
        frequency = _FREQUENCIES[note]
        fade = max(1, int(SAMPLE_RATE * 0.006))
        for i in range(count):
            envelope = min(1.0, i / fade, (count - i - 1) / fade)
            sample = int(18000 * envelope * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE))
            pcm.extend(sample.to_bytes(2, "little", signed=True))
    return bytes(pcm)
