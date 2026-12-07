/**
 * JARVIS cloud relay -- keeps your Telegram bot alive when your PC is off.
 * 2026-10-08. Runs free on Cloudflare Workers + D1.
 *
 *   Telegram --webhook--> this Worker --+--> PC online?  queue it; the PC picks it up
 *                                       |                within ~3 s and replies itself
 *                                       +--> PC offline? answer here with Gemini
 *                                                        (text + Google Search), and queue
 *                                                        anything that needs the PC for later
 *
 * The PC proves it's online by polling GET /pc/poll every few seconds.
 *
 * Setup is zero-config on the Cloudflare side: no secrets are typed into the
 * dashboard. The first PC to call POST /register claims this relay
 * (trust-on-first-use) and hands over the bot token, Gemini key, owner chat id
 * and a random PC key, all stored in your own D1 database. Every later
 * /register or /pc/* call must present that PC key. Telegram's calls must
 * present the webhook secret generated at registration.
 *
 * Binding required: D1 database bound as `DB`.
 */

const ONLINE_WINDOW_MS = 30_000; // PC counts as online if it polled within this
const PC_PICKUP_MS = 12_000; // if an "online" PC hasn't claimed a message by then, answer here
const GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.1-8b-instant"];  // 2026-11-18: llama-3.3-70b retired
const CLOUD_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"];
const MAX_RECENT = 16;
// 2026-10-11 Wake-on-LAN: a helper phone on the home network polls the relay
// and sends the magic packet, because a powered-off PC can't poll anything.
const WAKE_WINDOW_MS = 5 * 60_000; // a /wake request stays valid this long
const HELPER_FRESH_MS = 60_000; // helper counts as alive if it polled within this
const HELPER_SEEN_WRITE_MS = 60_000; // throttle D1 writes from helper polls
const INSTALL_CODE_MS = 15 * 60_000;
const WAKE_RE = /^\s*(\/wake|(please\s+)?(wake( up)?|turn on|power on|boot( up)?|switch on|start( up)?)\s+(up\s+)?(my\s+|the\s+)?(pc|computer|laptop|desktop)(\s+up)?\s*(please)?[.!]?\s*$)/i;
const MAC_RE = /^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$/i;
const PC_ACTION_RE =
  /\b(open|close|launch|start|run|click|type|play|pause|resume|stop|shut ?down|restart|lock|screenshot|screen|camera|volume|mute|minimi[sz]e|maximi[sz]e|file|folder|download|install|uninstall|delete|move|copy|paste|clipboard|app|desktop|computer|pc|laptop|chrome|spotify|vs ?code|excel|word|teams|discord|steam|valorant)\b/i;

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)`,
  `CREATE TABLE IF NOT EXISTS inbox (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     update_id INTEGER UNIQUE,
     chat_id TEXT NOT NULL,
     text TEXT NOT NULL,
     status TEXT NOT NULL,          -- pc | queued | claimed | cloud
     created_at INTEGER NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS cloud_turns (
     id INTEGER PRIMARY KEY AUTOINCREMENT,
     role TEXT NOT NULL, text TEXT NOT NULL, created_at INTEGER NOT NULL)`,
];

// ---------------------------------------------------------------- helpers

const json = (data, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });

const schemaReady = new WeakSet();
async function ensureSchema(db) {
  if (schemaReady.has(db)) return;
  for (const sql of SCHEMA) await db.prepare(sql).run();
  schemaReady.add(db);
}

async function getConfig(db) {
  const { results } = await db.prepare("SELECT key, value FROM config").all();
  const cfg = {};
  for (const row of results || []) cfg[row.key] = row.value;
  return cfg;
}

async function setConfig(db, entries) {
  for (const [key, value] of Object.entries(entries)) {
    await db
      .prepare("INSERT INTO config (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
      .bind(key, value == null ? "" : String(value))
      .run();
  }
}

function randomHex(bytes = 24) {
  const a = new Uint8Array(bytes);
  crypto.getRandomValues(a);
  return [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function safeEqual(a, b) {
  a = String(a || "");
  b = String(b || "");
  if (!a || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function telegram(env, cfg, method, payload) {
  const res = await env.fetch(`https://api.telegram.org/bot${cfg.bot_token}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  try {
    return await res.json();
  } catch {
    return { ok: false };
  }
}

async function sendText(env, cfg, chatId, text) {
  text = String(text || "").trim() || "(no reply)";
  for (let i = 0; i < text.length; i += 3900) {
    await telegram(env, cfg, "sendMessage", { chat_id: chatId, text: text.slice(i, i + 3900) });
  }
}

function pcOnline(cfg, now) {
  const seen = Number(cfg.last_seen || 0);
  return seen > 0 && now - seen < ONLINE_WINDOW_MS;
}

function ago(ms) {
  if (!ms) return "a while";
  const min = Math.round(ms / 60000);
  if (min < 1) return "moments";
  if (min < 60) return `${min} min`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} h` : `${Math.round(h / 24)} days`;
}

// ---------------------------------------------------------------- cloud brain

async function cloudAnswer(env, cfg, text, now) {
  const recent = JSON.parse(cfg.recent || "[]").slice(-MAX_RECENT);
  const cloud = (await env.DB.prepare("SELECT role, text FROM cloud_turns ORDER BY id DESC LIMIT 10").all()).results || [];
  const when = new Date(now).toLocaleString("en-US", { timeZone: cfg.timezone || "America/Chicago" });
  const system =
    "You are JARVIS, the user's personal assistant, answering over Telegram while their PC is OFF. " +
    "You can't control the PC, read their screen, files, email or calendar right now -- say so plainly " +
    "if asked, and offer to queue it. You CAN answer questions, think things through, and search the web. " +
    "Be concise (this is a chat), composed, lightly witty; no markdown headers. " +
    `Current time: ${when}.\n\nAbout the user (from their profile):\n${cfg.profile || "(none)"}`;
  const contents = [];
  for (const [role, t] of recent) contents.push({ role: role === "model" ? "model" : "user", parts: [{ text: String(t).slice(0, 2000) }] });
  for (const row of cloud.reverse()) contents.push({ role: row.role === "model" ? "model" : "user", parts: [{ text: row.text.slice(0, 2000) }] });
  contents.push({ role: "user", parts: [{ text }] });

  let lastError = "";
  for (const model of CLOUD_MODELS) {
    for (const withSearch of [true, false]) {
      const body = { systemInstruction: { parts: [{ text: system }] }, contents };
      if (withSearch) body.tools = [{ google_search: {} }];
      try {
        const res = await env.fetch(
          `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${cfg.gemini_key}`,
          { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(20000) },
        );
        if (!res.ok) {
          lastError = `${model} ${res.status}`;
          if (res.status === 400 && withSearch) continue; // retry without search tool
          break; // 429/5xx/404: next model
        }
        const data = await res.json();
        const parts = data?.candidates?.[0]?.content?.parts || [];
        const answer = parts.map((p) => p.text || "").join("").trim();
        if (answer) return answer;
        lastError = `${model} empty`;
        break;
      } catch (e) {
        lastError = `${model} ${e && e.name}`;
        break;
      }
    }
  }
  // 2026-10-25: Gemini's free quota ran dry and every Telegram message got
  // "models aren't answering". Groq (free, separate quota) is the backup.
  if (cfg.groq_key) {
    const messages = [{ role: "system", content: system }];
    for (const c of contents) messages.push({ role: c.role === "model" ? "assistant" : "user", content: c.parts[0].text });
    for (const model of GROQ_MODELS) {
      try {
        const res = await env.fetch("https://api.groq.com/openai/v1/chat/completions", {
          method: "POST",
          headers: { "content-type": "application/json", authorization: `Bearer ${cfg.groq_key}`, "user-agent": "jarvis/1.0" },
          body: JSON.stringify({ model, messages, max_tokens: 600, temperature: 0.6 }),
          signal: AbortSignal.timeout(20000),
        });
        if (!res.ok) { lastError += `; groq ${res.status}`; continue; }
        const data = await res.json();
        const answer = (data?.choices?.[0]?.message?.content || "").replace(/<think>[\s\S]*?<\/think>/g, "").trim();
        if (answer) return answer;
      } catch (e) {
        lastError += `; groq ${e && e.name}`;
      }
    }
  }
  return `I'm running from the cloud while your PC is off, and my models aren't answering right now (${lastError}). Try again in a bit.`;
}

async function logCloudTurn(db, role, text, now) {
  await db.prepare("INSERT INTO cloud_turns (role, text, created_at) VALUES (?, ?, ?)").bind(role, String(text).slice(0, 4000), now).run();
}

async function handleOffline(env, cfg, chatId, text, now) {
  const lower = text.trim().toLowerCase();
  const lastSeen = Number(cfg.last_seen || 0) || Number(cfg.last_online || 0);
  const offlineFor = lastSeen ? ago(now - lastSeen) : "a while";
  if (lower === "/status" || lower === "status") {
    const q = await env.DB.prepare("SELECT COUNT(*) AS n FROM inbox WHERE status = 'queued'").first();
    return sendText(env, cfg, chatId, `Your PC is offline (last seen ${offlineFor} ago). I'm answering from the cloud. ${q?.n || 0} task(s) queued for when it's back. ${helperStatus(cfg, now)}`);
  }
  if (["/log", "/screen", "/screenshot", "/stoplive", "/selfcheck"].includes(lower) || lower.startsWith("/live")) {
    return sendText(env, cfg, chatId, `Your PC is offline (last seen ${offlineFor} ago), so I can't do ${lower.split(" ")[0]} right now. Turn it on and try again.`);
  }
  if (lower === "/queue") {
    const { results } = await env.DB.prepare("SELECT text FROM inbox WHERE status = 'queued' ORDER BY id").all();
    return sendText(env, cfg, chatId, results?.length ? "Queued for your PC:\n" + results.map((r, i) => `${i + 1}. ${r.text}`).join("\n") : "Nothing queued.");
  }
  if (lower === "/clearqueue") {
    await env.DB.prepare("UPDATE inbox SET status = 'cloud' WHERE status = 'queued'").run();
    return sendText(env, cfg, chatId, "Queue cleared.");
  }
  if (lower === "/start" || lower === "/help") {
    return sendText(env, cfg, chatId, "I'm JARVIS. Your PC is off right now, so I'm answering from the cloud: questions, planning and web search work; anything that needs your PC gets queued (/queue to see it, /clearqueue to drop it). /wake turns the PC on (set it up with /wakesetup).");
  }

  await telegram(env, cfg, "sendChatAction", { chat_id: chatId, action: "typing" });
  if (PC_ACTION_RE.test(text)) {
    await env.DB.prepare("INSERT INTO inbox (chat_id, text, status, created_at) VALUES (?, ?, 'queued', ?)").bind(chatId, text, now).run();
    await logCloudTurn(env.DB, "user", text, now);
    const reply = `Your PC is off (last seen ${offlineFor} ago), so I've queued that: "${text}". I'll do it as soon as the PC is back -- anything risky will still ask you first. (/queue to see, /clearqueue to cancel)`;
    await logCloudTurn(env.DB, "model", reply, now);
    return sendText(env, cfg, chatId, reply);
  }
  const answer = await cloudAnswer(env, cfg, text, now);
  await logCloudTurn(env.DB, "user", text, now);
  await logCloudTurn(env.DB, "model", answer, now);
  return sendText(env, cfg, chatId, answer);
}

// ---------------------------------------------------------------- wake-on-LAN

function helperStatus(cfg, now) {
  if (!cfg.helper_key) return "No wake helper set up (/wakesetup).";
  const seen = Number(cfg.helper_seen || 0);
  return seen && now - seen < HELPER_FRESH_MS + HELPER_SEEN_WRITE_MS
    ? "Wake helper phone: online."
    : `Wake helper phone: last checked in ${seen ? ago(now - seen) + " ago" : "never"}.`;
}

async function wakeRequest(env, cfg, chatId, now) {
  if (pcOnline(cfg, now)) return sendText(env, cfg, chatId, "Your PC is already on, sir.");
  if (!cfg.wake_mac) {
    return sendText(env, cfg, chatId, "I don't know your PC's network address yet. Start Jarvis on the PC once (it shares it automatically), then /wake will work.");
  }
  if (!cfg.helper_key) {
    return sendText(env, cfg, chatId, "No wake helper is set up yet. Send /wakesetup -- it takes two minutes on a spare Android phone.");
  }
  await setConfig(env.DB, { wake_requested_at: now, wake_handed_at: "", wake_chat: chatId });
  const seen = Number(cfg.helper_seen || 0);
  const fresh = seen && now - seen < HELPER_FRESH_MS + HELPER_SEEN_WRITE_MS;
  return sendText(env, cfg, chatId, fresh
    ? "Waking your PC -- the helper phone will send the signal within about 10 seconds."
    : `Wake queued, but your helper phone last checked in ${seen ? ago(now - seen) + " ago" : "never"}. Make sure Termux is running on it; it'll fire if the phone checks in within 5 minutes.`);
}

async function wakeSetup(env, cfg, chatId, origin, now) {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  const code = [...bytes].map((b) => alphabet[b % alphabet.length]).join("");
  await setConfig(env.DB, { install_code: code, install_code_at: now });
  const lines = [
    "Wake helper setup (spare Android phone on your home Wi-Fi, PC on Ethernet):",
    "",
    "1. Install Termux from F-Droid (f-droid.org/packages/com.termux).",
    "2. Open Termux and paste this (the link works once, for 15 minutes):",
    "",
    `pkg install -y python && curl -fsSL ${origin}/helper/install/${code} -o jarvis_wake.py && termux-wake-lock && python jarvis_wake.py`,
    "",
    "3. Leave the phone plugged in, and turn off battery optimisation for Termux (Settings > Apps > Termux > Battery > Unrestricted).",
    "",
    "Then send /wake whenever your PC is off. After a phone restart, open Termux and run: termux-wake-lock && python jarvis_wake.py",
  ];
  if (!cfg.wake_mac) lines.push("", "Note: start Jarvis on the PC once first so I learn its network address.");
  return sendText(env, cfg, chatId, lines.join("\n"));
}

function helperScript(origin, key) {
  return `# JARVIS wake helper -- runs on an always-on phone on your home network.
# Polls the relay every 10 s; on /wake it sends a Wake-on-LAN magic packet.
import json, socket, time, urllib.request

RELAY = ${JSON.stringify(origin)}
KEY = ${JSON.stringify(key)}
POLL_SECONDS = 10


def call(path, body=None):
    req = urllib.request.Request(
        RELAY + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"x-helper-key": KEY, "content-type": "application/json", "user-agent": "jarvis-wake-helper"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def local_broadcasts():
    targets = {"255.255.255.255"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        targets.add(".".join(ip.split(".")[:3] + ["255"]))
    except OSError:
        pass
    return sorted(targets)


def send_magic(mac):
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    packet = b"\\xff" * 6 + raw * 16
    sent = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for _ in range(3):
        for target in local_broadcasts():
            for port in (9, 7):
                try:
                    s.sendto(packet, (target, port))
                    sent.append(f"{target}:{port}")
                except OSError:
                    pass
        time.sleep(0.3)
    s.close()
    return sorted(set(sent))


def main():
    print("JARVIS wake helper running. Keep Termux open; Ctrl+C to stop.")
    failures = 0
    while True:
        try:
            job = call("/helper/poll")
            failures = 0
            if job.get("wake") and job.get("mac"):
                targets = send_magic(job["mac"])
                print(time.strftime("%H:%M:%S"), "magic packet ->", job["mac"], targets)
                call("/helper/ack", {"ok": bool(targets), "detail": ", ".join(targets)})
            elif job.get("error"):
                print("relay says:", job["error"])
        except Exception as exc:
            failures += 1
            print(time.strftime("%H:%M:%S"), "poll failed:", exc)
            time.sleep(min(60, 5 * failures))
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
`;
}

async function helperRoute(request, env, url) {
  const now = Date.now();
  const cfg = await getConfig(env.DB);
  const install = url.pathname.match(/^\/helper\/install\/([A-Z0-9]{8})$/);
  if (request.method === "GET" && install) {
    const fresh = now - Number(cfg.install_code_at || 0) < INSTALL_CODE_MS;
    if (!cfg.install_code || !fresh || !safeEqual(install[1], cfg.install_code)) return new Response("expired or unknown code -- send /wakesetup again", { status: 404 });
    const key = randomHex(24);
    await setConfig(env.DB, { helper_key: key, install_code: "", helper_seen: now });
    return new Response(helperScript(url.origin, key), { headers: { "content-type": "text/x-python; charset=utf-8" } });
  }
  if (!cfg.helper_key || !safeEqual(request.headers.get("x-helper-key"), cfg.helper_key)) return json({ ok: false, error: "unauthorized" }, 401);
  if (request.method === "GET" && url.pathname === "/helper/poll") {
    const update = {};
    if (now - Number(cfg.helper_seen || 0) > HELPER_SEEN_WRITE_MS) update.helper_seen = now;
    const requested = Number(cfg.wake_requested_at || 0);
    const pending = requested && now - requested < WAKE_WINDOW_MS && !cfg.wake_handed_at && MAC_RE.test(cfg.wake_mac || "");
    if (pending) update.wake_handed_at = now;
    if (Object.keys(update).length) await setConfig(env.DB, update);
    return json(pending ? { ok: true, wake: true, mac: cfg.wake_mac } : { ok: true, wake: false });
  }
  if (request.method === "POST" && url.pathname === "/helper/ack") {
    const body = await request.json().catch(() => ({}));
    await setConfig(env.DB, { wake_requested_at: "", wake_sent_at: body.ok ? now : "" });
    const chat = cfg.wake_chat || cfg.owner_id;
    if (chat) {
      await sendText(env, cfg, chat, body.ok
        ? "Wake signal sent. Your PC should boot in about a minute -- I'll tell you when Jarvis is back."
        : "The helper phone couldn't send the wake signal. Is it on your home Wi-Fi?");
    }
    return json({ ok: true });
  }
  return new Response("not found", { status: 404 });
}

// ---------------------------------------------------------------- routes

async function register(request, env, url) {
  const body = await request.json().catch(() => ({}));
  const cfg = await getConfig(env.DB);
  if (cfg.pc_key && !safeEqual(request.headers.get("x-pc-key"), cfg.pc_key)) {
    return json({ ok: false, error: "already registered to another PC" }, 403);
  }
  const pcKey = String(body.pc_key || "");
  if (pcKey.length < 32) return json({ ok: false, error: "pc_key must be at least 32 characters" }, 400);
  if (!body.bot_token || !body.owner_id || !body.gemini_key) return json({ ok: false, error: "bot_token, owner_id and gemini_key are required" }, 400);

  const me = await telegram(env, { bot_token: body.bot_token }, "getMe", {});
  if (!me.ok) return json({ ok: false, error: "Telegram rejected the bot token" }, 400);

  const webhookSecret = cfg.webhook_secret || randomHex(24);
  await setConfig(env.DB, {
    pc_key: pcKey,
    bot_token: body.bot_token,
    gemini_key: body.gemini_key,
    groq_key: String(body.groq_key || cfg.groq_key || ""),
    owner_id: String(body.owner_id),
    profile: String(body.profile || cfg.profile || "").slice(0, 6000),
    timezone: body.timezone || cfg.timezone || "America/Chicago",
    webhook_secret: webhookSecret,
    registered_at: Date.now(),
    last_seen: Date.now(),
  });
  const hook = await telegram(env, { bot_token: body.bot_token }, "setWebhook", {
    url: `${url.origin}/tg`,
    secret_token: webhookSecret,
    allowed_updates: ["message", "edited_message"],
    drop_pending_updates: false,
  });
  return json({ ok: !!hook.ok, bot: me.result?.username, webhook: hook.description || "" });
}

async function telegramWebhook(request, env, ctx) {
  const cfg = await getConfig(env.DB);
  if (!cfg.webhook_secret || !safeEqual(request.headers.get("x-telegram-bot-api-secret-token"), cfg.webhook_secret)) {
    return new Response("forbidden", { status: 403 });
  }
  const update = await request.json().catch(() => ({}));
  const message = update.message || update.edited_message || {};
  const text = String(message.text || "").trim();
  const chatId = String(message.chat?.id || "");
  if (!text || !chatId || chatId !== String(cfg.owner_id)) return new Response("ok"); // strangers: silently ignored

  const now = Date.now();
  const lower = text.toLowerCase();
  if (lower === "/wakesetup" || WAKE_RE.test(text)) {
    if (update.update_id != null) {
      const dup = await env.DB
        .prepare("INSERT OR IGNORE INTO inbox (update_id, chat_id, text, status, created_at) VALUES (?, ?, ?, 'cloud', ?)")
        .bind(update.update_id, chatId, text, now)
        .run();
      if (!dup.meta?.changes) return new Response("ok");
    }
    const origin = new URL(request.url).origin;
    ctx.waitUntil(lower === "/wakesetup" ? wakeSetup(env, cfg, chatId, origin, now) : wakeRequest(env, cfg, chatId, now));
    return new Response("ok");
  }
  if (pcOnline(cfg, now)) {
    const res = await env.DB
      .prepare("INSERT OR IGNORE INTO inbox (update_id, chat_id, text, status, created_at) VALUES (?, ?, ?, 'pc', ?)")
      .bind(update.update_id ?? null, chatId, text, now)
      .run();
    if (!res.meta?.changes) return new Response("ok"); // duplicate delivery
    const id = res.meta.last_row_id;
    // Safety net: if the PC went quiet right after its last poll, answer here.
    ctx.waitUntil(
      (async () => {
        await new Promise((r) => setTimeout(r, PC_PICKUP_MS));
        const row = await env.DB.prepare("SELECT status FROM inbox WHERE id = ?").bind(id).first();
        if (row?.status === "pc") {
          await env.DB.prepare("UPDATE inbox SET status = 'cloud' WHERE id = ? AND status = 'pc'").bind(id).run();
          await handleOffline(env, await getConfig(env.DB), chatId, text, Date.now());
        }
      })(),
    );
    return new Response("ok");
  }
  if (update.update_id != null) {
    const dup = await env.DB
      .prepare("INSERT OR IGNORE INTO inbox (update_id, chat_id, text, status, created_at) VALUES (?, ?, ?, 'cloud', ?)")
      .bind(update.update_id, chatId, text, now)
      .run();
    if (!dup.meta?.changes) return new Response("ok");
  }
  ctx.waitUntil(handleOffline(env, cfg, chatId, text, now));
  return new Response("ok");
}

async function pcAuth(request, env) {
  const cfg = await getConfig(env.DB);
  if (!cfg.pc_key || !safeEqual(request.headers.get("x-pc-key"), cfg.pc_key)) return null;
  return cfg;
}

async function pcPoll(env, cfg) {
  const now = Date.now();
  const update = { last_seen: now, last_online: now };
  const wokeAt = Number(cfg?.wake_sent_at || 0);
  if (wokeAt) {
    update.wake_sent_at = "";
    if (now - wokeAt < 15 * 60_000 && (cfg.wake_chat || cfg.owner_id)) {
      await sendText(env, cfg, cfg.wake_chat || cfg.owner_id, "Your PC is on and Jarvis is back online.");
    }
  }
  await setConfig(env.DB, update);
  const { results } = await env.DB
    .prepare("SELECT id, chat_id, text, status, created_at FROM inbox WHERE status IN ('pc', 'queued') ORDER BY id LIMIT 10")
    .all();
  const messages = results || [];
  for (const m of messages) await env.DB.prepare("UPDATE inbox SET status = 'claimed' WHERE id = ?").bind(m.id).run();
  const turns = (await env.DB.prepare("SELECT id, role, text, created_at FROM cloud_turns ORDER BY id LIMIT 50").all()).results || [];
  if (turns.length) await env.DB.prepare("DELETE FROM cloud_turns WHERE id <= ?").bind(turns[turns.length - 1].id).run();
  // Keep the inbox small.
  await env.DB.prepare("DELETE FROM inbox WHERE status IN ('claimed', 'cloud') AND created_at < ?").bind(now - 7 * 86400000).run();
  return json({
    ok: true,
    messages: messages.map((m) => ({ id: m.id, chat_id: m.chat_id, text: m.text, queued: m.status === "queued", created_at: m.created_at })),
    cloud_turns: turns.map((t) => ({ role: t.role, text: t.text, created_at: t.created_at })),
  });
}

export default {
  async fetch(request, env, ctx) {
    env.fetch = env.fetch || ((...a) => fetch(...a)); // injectable for tests
    const url = new URL(request.url);
    await ensureSchema(env.DB);
    try {
      if (request.method === "GET" && url.pathname === "/") return new Response("JARVIS relay is running.");
      if (request.method === "POST" && url.pathname === "/register") return await register(request, env, url);
      if (request.method === "POST" && url.pathname === "/tg") return await telegramWebhook(request, env, ctx);
      if (url.pathname.startsWith("/helper/")) return await helperRoute(request, env, url);
      if (url.pathname.startsWith("/pc/")) {
        const cfg = await pcAuth(request, env);
        if (!cfg) return json({ ok: false, error: "unauthorized" }, 401);
        if (request.method === "GET" && url.pathname === "/pc/poll") return await pcPoll(env, cfg);
        if (request.method === "POST" && url.pathname === "/pc/sync") {
          const body = await request.json().catch(() => ({}));
          const update = {};
          if (typeof body.profile === "string") update.profile = body.profile.slice(0, 6000);
          if (Array.isArray(body.recent)) update.recent = JSON.stringify(body.recent.slice(-MAX_RECENT));
          if (typeof body.gemini_key === "string" && body.gemini_key) update.gemini_key = body.gemini_key;
          if (typeof body.groq_key === "string" && body.groq_key) update.groq_key = body.groq_key;
          if (typeof body.wake_mac === "string" && MAC_RE.test(body.wake_mac)) update.wake_mac = body.wake_mac.toUpperCase().replace(/-/g, ":");
          await setConfig(env.DB, update);
          return json({ ok: true });
        }
        if (request.method === "POST" && url.pathname === "/pc/offline") {
          await setConfig(env.DB, { last_seen: 0 });
          return json({ ok: true });
        }
      }
      return new Response("not found", { status: 404 });
    } catch (e) {
      return json({ ok: false, error: String(e && e.message) }, 500);
    }
  },
};
