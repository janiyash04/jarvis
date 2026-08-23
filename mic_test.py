"""One-off diagnostic: isolates whether the problem is (a) the microphone
not capturing audio at all, or (b) Google's speech-recognition not
understanding what it captured. Run directly: python mic_test.py"""

import speech_recognition as sr

r = sr.Recognizer()

print("Available microphones:")
for i, name in enumerate(sr.Microphone.list_microphone_names()):
    print(f"  [{i}] {name}")

print("\nUsing the default microphone. Calibrating for ambient noise (1.5s, stay quiet)...")
with sr.Microphone() as source:
    r.adjust_for_ambient_noise(source, duration=1.5)
    print(f"Energy threshold set to: {r.energy_threshold:.1f}")
    print("Now SAY SOMETHING (you have 6 seconds)...")
    try:
        audio = r.listen(source, timeout=6, phrase_time_limit=5)
    except sr.WaitTimeoutError:
        print("RESULT: Timed out -- no speech was detected at all. The mic isn't picking up audio "
              "(wrong input device, muted, or OS permission blocking Python).")
        raise SystemExit

print("Audio captured. Sending to Google for recognition...")
try:
    text = r.recognize_google(audio)
    print(f"RESULT: Heard: {text!r}")
except sr.UnknownValueError:
    print("RESULT: Audio was captured (so the mic works) but Google couldn't understand it -- "
          "try speaking louder/clearer and closer to the mic.")
except sr.RequestError as e:
    print(f"RESULT: Audio was captured but the Google Speech API request failed: {e} "
          "-- check your internet connection.")
