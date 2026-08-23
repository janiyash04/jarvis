"""
Standalone sanity check for text-to-speech, with no mic, wake word, or
Gemini API involved. Run this first if Jarvis isn't making any sound:

    python test_voice.py

If you hear nothing here, it's a Windows/audio issue, not a Jarvis bug —
check your default playback device and volume mixer (search "Volume Mixer"
in the Start menu and make sure Python/this console isn't muted).
"""

import voice

print("Attempting to speak now...")
voice.speak("Testing, one, two, three. Can you hear me?")
print("Done. If you heard nothing, check your Windows volume mixer and default playback device.")
