import json, urllib.request, pathlib
env = {}
for line in pathlib.Path(__file__).with_name(".env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1); env[k.strip()] = v.strip().strip('"')
def post(url, key, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "jarvis/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return "OK: " + json.loads(r.read())["choices"][0]["message"]["content"][:80]
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read()[:200]!r}"
    except Exception as e:
        return f"ERR {e}"
out = []
out.append("NVIDIA " + env.get("NVIDIA_MODEL","") + " -> " + post("https://integrate.api.nvidia.com/v1/chat/completions", env.get("NVIDIA_API_KEY",""), {"model": env.get("NVIDIA_MODEL","moonshotai/kimi-k3"), "messages":[{"role":"user","content":"Reply with just OK"}], "max_tokens": 30}))
out.append("Groq -> " + post("https://api.groq.com/openai/v1/chat/completions", env.get("GROQ_API_KEY",""), {"model": "openai/gpt-oss-120b", "messages":[{"role":"user","content":"Reply with just OK"}], "max_tokens": 30}))
out.append("OpenRouter -> " + post("https://openrouter.ai/api/v1/chat/completions", env.get("OPENROUTER_API_KEY",""), {"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "messages":[{"role":"user","content":"Reply with just OK"}], "max_tokens": 30}))
pathlib.Path(__file__).parent.joinpath("logs", "check_keys_result.txt").write_text("\n".join(out))
print("\n".join(out))
