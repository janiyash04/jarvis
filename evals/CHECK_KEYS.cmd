@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe check_keys.py
venv\Scripts\python.exe -c "import fast_lane,time;from dotenv import load_dotenv;load_dotenv();t=time.time();r=fast_lane.answer('hey jarvis, how are you?');open('evals/results/fast_lane.txt','w').write(f'{time.time()-t:.2f}s {r!r}')"
