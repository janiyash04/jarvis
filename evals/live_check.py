"""Realtime voice smoke test: connect to Gemini Live, time the first audio,
and prove tool calls go through the gateway. Writes evals/results/live.md."""
import asyncio, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
from google.genai import types
import genai_factory, live_voice
lines = [f"model: {live_voice.model()}  voice: {live_voice.voice_name()}"]

async def ask(session, text, play):
    t = time.time(); first = None; audio = 0; said = ""; tools = []
    await session.send_realtime_input(text=text)
    done = False
    while not done and time.time() - t < 25:
        async for msg in session.receive():   # one model turn per pass
            sc = msg.server_content
            if msg.tool_call:
                resps = []
                for fc in msg.tool_call.function_calls:
                    r = live_voice.run_tool(fc.name, dict(fc.args or {}), text)
                    tools.append(f"{fc.name}->{r['state']}")
                    resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response=r))
                await session.send_tool_response(function_responses=resps)
                continue
            if sc and sc.model_turn:
                for p in sc.model_turn.parts or []:
                    if p.inline_data and p.inline_data.data:
                        first = first or time.time() - t
                        audio += len(p.inline_data.data)
                        play(p.inline_data.data)
            if sc and sc.output_transcription and sc.output_transcription.text:
                said += sc.output_transcription.text
            if sc and sc.turn_complete and (audio or not tools):
                done = True
    return first, audio / (2 * live_voice.OUT_RATE), said.strip(), tools

async def main():
    import voice
    player = live_voice._Player(voice._get_pyaudio())
    client = genai_factory.make_client(60.0)
    t = time.time()
    try:
        async with client.aio.live.connect(model=live_voice.model(), config=live_voice.build_config(types)) as s:
            lines.append(f"connect: {time.time()-t:.2f}s")
            for q in ["Say exactly: realtime voice is online.", "What's today's date? Use your tool."]:
                first, secs, said, tools = await ask(s, q, player.play)
                lines.append(f"{q!r}: first audio {first and round(first,2)}s, {secs:.1f}s of speech, tools={tools}, said={said!r}")
    except Exception as e:
        lines.append(f"ERROR {type(e).__name__}: {str(e)[:400]}")
    await asyncio.sleep(3)
    player.close()

asyncio.run(main())
os.makedirs("evals/results", exist_ok=True)
open("evals/results/live.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n".join(lines))
