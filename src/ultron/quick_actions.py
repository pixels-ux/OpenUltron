"""Quick actions shown when the pointer rests on the floating orb.

Each item is (label, prompt). An empty prompt means hide the orb.
The prompt goes to Ultron as a normal question; the instant commands in
``ultron_brain`` answer most of them without a model call.
"""

QUICK_ACTIONS = (
    ("Where am I?", "What am I looking at right now?"),
    ("What time is it?", "What time is it?"),
    ("Play / pause music", "Pause the music"),
    ("Mute sound", "Mute the sound"),
    ("Volume up", "Turn the volume up"),
    ("Volume down", "Turn the volume down"),
    ("Lock screen", "Lock my screen"),
    ("Hide orb", ""),
)
