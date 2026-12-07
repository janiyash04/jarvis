// Tests for relay/worker.js against a real SQLite (node:sqlite) standing in for D1.
import { DatabaseSync } from "node:sqlite";
import assert from "node:assert/strict";
import worker from "./worker.js";

class FakeD1 {
  constructor() { this.db = new DatabaseSync(":memory:"); }
  prepare(sql) {
    const db = this.db;
    let args = [];
    const stmt = {
      bind(...a) { args = a.map((v) => (v === undefined ? null : v)); return stmt; },
      async run() {
        const r = db.prepare(sql).run(...args);
        return { meta: { changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid) } };
      },
      async all() { return { results: db.prepare(sql).all(...args) }; },
      async first() { return db.prepare(sql).get(...args) ?? null; },
    };
    return stmt;
  }
}

function makeEnv() {
  const sent = [];
  const env = {
    DB: new FakeD1(),
    sent,
    geminiReply: "Cloud answer.",
    fetch: async (url, init = {}) => {
      const body = init.body ? JSON.parse(init.body) : {};
      if (url.startsWith("https://api.telegram.org/")) {
        const method = url.split("/").pop();
        sent.push({ method, body });
        if (method === "getMe") return Response.json({ ok: true, result: { username: "test_bot" } });
        return Response.json({ ok: true });
      }
      if (url.startsWith("https://generativelanguage.googleapis.com/")) {
        sent.push({ method: "gemini", body, url });
        return Response.json({ candidates: [{ content: { parts: [{ text: env.geminiReply }] } }] });
      }
      throw new Error("unexpected fetch " + url);
    },
  };
  return env;
}

const ctxs = [];
const ctx = { waitUntil(p) { ctxs.push(p); } };
const flush = async () => { while (ctxs.length) await ctxs.shift(); };
const PC_KEY = "k".repeat(40);
const req = (path, { method = "GET", body, headers = {} } = {}) =>
  new Request("https://relay.example.workers.dev" + path, {
    method, headers: { "content-type": "application/json", ...headers }, body: body ? JSON.stringify(body) : undefined,
  });

async function register(env, extra = {}) {
  return worker.fetch(req("/register", { method: "POST", body: {
    bot_token: "123:abc", gemini_key: "g", owner_id: "42", pc_key: PC_KEY, profile: "Name: Yash", ...extra,
  } }), env, ctx);
}

async function secretOf(env) {
  return (await env.DB.prepare("SELECT value FROM config WHERE key = 'webhook_secret'").first()).value;
}

async function tg(env, text, { chat = 42, update_id = Math.floor(Math.random() * 1e9), secret } = {}) {
  return worker.fetch(req("/tg", { method: "POST",
    headers: { "x-telegram-bot-api-secret-token": secret ?? (await secretOf(env)) },
    body: { update_id, message: { chat: { id: chat }, text } } }), env, ctx);
}

const poll = (env, key = PC_KEY) => worker.fetch(req("/pc/poll", { headers: { "x-pc-key": key } }), env, ctx);
const tests = [];
const test = (name, fn) => tests.push([name, fn]);

test("registration sets the webhook with a secret and is trust-on-first-use", async () => {
  const env = makeEnv();
  const r = await (await register(env)).json();
  assert.equal(r.ok, true);
  const hook = env.sent.find((s) => s.method === "setWebhook");
  assert.equal(hook.body.url, "https://relay.example.workers.dev/tg");
  assert.ok(hook.body.secret_token.length >= 32);
  const hijack = await worker.fetch(req("/register", { method: "POST", body: {
    bot_token: "999:evil", gemini_key: "x", owner_id: "1", pc_key: "e".repeat(40) } }), env, ctx);
  assert.equal(hijack.status, 403);
});

test("telegram calls without the secret are rejected", async () => {
  const env = makeEnv(); await register(env);
  assert.equal((await tg(env, "hi", { secret: "wrong" })).status, 403);
});

test("strangers are ignored", async () => {
  const env = makeEnv(); await register(env); await env.DB.prepare("UPDATE config SET value='0' WHERE key='last_seen'").run();
  env.sent.length = 0;
  await tg(env, "hello", { chat: 7 }); await flush();
  assert.equal(env.sent.length, 0);
});

test("PC online: message is queued for the PC, not answered by the cloud", async () => {
  const env = makeEnv(); await register(env);
  await poll(env); env.sent.length = 0;
  await tg(env, "what's the weather");
  const body = await (await poll(env)).json();
  assert.equal(body.messages.length, 1);
  assert.equal(body.messages[0].text, "what's the weather");
  assert.equal(body.messages[0].queued, false);
  await flush(); // pickup safety net sees it claimed and does nothing
  assert.equal(env.sent.filter((s) => s.method === "gemini").length, 0);
});

test("PC offline: question answered by cloud Gemini with profile + search", async () => {
  const env = makeEnv(); await register(env);
  await worker.fetch(req("/pc/offline", { method: "POST", headers: { "x-pc-key": PC_KEY } }), env, ctx);
  env.sent.length = 0;
  await tg(env, "explain black holes simply"); await flush();
  const gem = env.sent.find((s) => s.method === "gemini");
  assert.ok(gem.body.systemInstruction.parts[0].text.includes("Name: Yash"));
  assert.deepEqual(gem.body.tools, [{ google_search: {} }]);
  const reply = env.sent.find((s) => s.method === "sendMessage");
  assert.equal(reply.body.text, "Cloud answer.");
});

test("PC offline: PC actions are queued and delivered when it's back, with the cloud chat", async () => {
  const env = makeEnv(); await register(env);
  await worker.fetch(req("/pc/offline", { method: "POST", headers: { "x-pc-key": PC_KEY } }), env, ctx);
  await tg(env, "open spotify and play my liked songs"); await flush();
  assert.ok(env.sent.some((s) => s.method === "sendMessage" && /queued/.test(s.body.text)));
  const body = await (await poll(env)).json();
  assert.equal(body.messages[0].queued, true);
  assert.equal(body.cloud_turns.length, 2);
  const again = await (await poll(env)).json();
  assert.equal(again.messages.length, 0);
  assert.equal(again.cloud_turns.length, 0);
});

test("duplicate telegram deliveries are processed once", async () => {
  const env = makeEnv(); await register(env); await poll(env);
  await tg(env, "x", { update_id: 5 }); await tg(env, "x", { update_id: 5 });
  assert.equal((await (await poll(env)).json()).messages.length, 1);
});

test("pc endpoints need the pc key", async () => {
  const env = makeEnv(); await register(env);
  assert.equal((await poll(env, "nope")).status, 401);
});

test("models down: honest message instead of silence", async () => {
  const env = makeEnv(); await register(env);
  await worker.fetch(req("/pc/offline", { method: "POST", headers: { "x-pc-key": PC_KEY } }), env, ctx);
  const realFetch = env.fetch;
  env.fetch = async (url, init) => url.includes("generativelanguage") ? new Response("busy", { status: 503 }) : realFetch(url, init);
  env.sent.length = 0;
  await tg(env, "hello there"); await flush();
  assert.match(env.sent.find((s) => s.method === "sendMessage").body.text, /aren't answering/);
});

test("gemini rate-limited: groq answers instead", async () => {
  const env = makeEnv(); await register(env, { groq_key: "gk" });
  await worker.fetch(req("/pc/offline", { method: "POST", headers: { "x-pc-key": PC_KEY } }), env, ctx);
  const realFetch = env.fetch;
  env.fetch = async (url, init) => {
    if (url.includes("generativelanguage")) return new Response("quota", { status: 429 });
    if (url.includes("api.groq.com")) return Response.json({ choices: [{ message: { content: "Groq answer." } }] });
    return realFetch(url, init);
  };
  env.sent.length = 0;
  await tg(env, "hello there"); await flush();
  assert.equal(env.sent.find((s) => s.method === "sendMessage").body.text, "Groq answer.");
});

test("PC looked online but never picked up: cloud answers after the pickup window", async () => {
  const env = makeEnv(); await register(env); await poll(env);
  env.sent.length = 0;
  await tg(env, "tell me a fun fact"); await flush();
  assert.equal(env.sent.find((s) => s.method === "sendMessage").body.text, "Cloud answer.");
  assert.equal((await (await poll(env)).json()).messages.length, 0);
});


const sync = (env, body) => worker.fetch(req("/pc/sync", { method: "POST", headers: { "x-pc-key": PC_KEY }, body }), env, ctx);
const offline = (env) => worker.fetch(req("/pc/offline", { method: "POST", headers: { "x-pc-key": PC_KEY } }), env, ctx);
const lastText = (env) => [...env.sent].reverse().find((s) => s.method === "sendMessage")?.body.text || "";

async function setupHelper(env) {
  await tg(env, "/wakesetup"); await flush();
  const code = lastText(env).match(/helper\/install\/([A-Z0-9]{8})/)[1];
  const res = await worker.fetch(req(`/helper/install/${code}`), env, ctx);
  const script = await res.text();
  const key = script.match(/KEY = "([0-9a-f]+)"/)[1];
  return { code, script, key };
}
const helperPoll = (env, key) => worker.fetch(req("/helper/poll", { headers: { "x-helper-key": key } }), env, ctx);

test("wake: full flow from /wakesetup to 'back online'", async () => {
  const env = makeEnv(); await register(env);
  await sync(env, { wake_mac: "aa-bb-cc-dd-ee-ff" });
  await offline(env);
  const { key, script } = await setupHelper(env);
  assert.ok(script.includes("send_magic") && script.includes("https://relay.example.workers.dev"));
  env.sent.length = 0;
  await tg(env, "/wake"); await flush();
  assert.match(lastText(env), /Waking your PC/);
  const job = await (await helperPoll(env, key)).json();
  assert.deepEqual(job, { ok: true, wake: true, mac: "AA:BB:CC:DD:EE:FF" });
  assert.equal((await (await helperPoll(env, key)).json()).wake, false); // handed out once
  await worker.fetch(req("/helper/ack", { method: "POST", headers: { "x-helper-key": key }, body: { ok: true } }), env, ctx);
  assert.match(lastText(env), /Wake signal sent/);
  await poll(env);
  assert.match(lastText(env), /back online/);
  env.sent.length = 0; await poll(env);
  assert.equal(lastText(env), ""); // announced once only
});

test("wake: natural phrasing works, PC already on says so", async () => {
  const env = makeEnv(); await register(env); await poll(env);
  env.sent.length = 0;
  await tg(env, "turn on my pc"); await flush();
  assert.match(lastText(env), /already on/);
  assert.equal((await (await poll(env)).json()).messages.length, 0); // not forwarded to the PC
});

test("wake: missing MAC or helper explains what to do", async () => {
  const env = makeEnv(); await register(env); await offline(env);
  await tg(env, "/wake"); await flush();
  assert.match(lastText(env), /network address/);
  await sync(env, { wake_mac: "AA:BB:CC:DD:EE:FF" });
  await tg(env, "wake up my computer"); await flush();
  assert.match(lastText(env), /\/wakesetup/);
});

test("wake: install codes are one-time and helper key is required", async () => {
  const env = makeEnv(); await register(env);
  const { code, key } = await setupHelper(env);
  assert.equal((await worker.fetch(req(`/helper/install/${code}`), env, ctx)).status, 404);
  assert.equal((await helperPoll(env, "x".repeat(48))).status, 401);
  assert.equal((await helperPoll(env, key)).status, 200);
});

test("wake: stale requests expire, bad MACs are ignored", async () => {
  const env = makeEnv(); await register(env);
  await sync(env, { wake_mac: "not-a-mac" });
  assert.equal(await env.DB.prepare("SELECT value FROM config WHERE key='wake_mac'").first(), null);
  await sync(env, { wake_mac: "11:22:33:44:55:66" }); await offline(env);
  const { key } = await setupHelper(env);
  await tg(env, "/wake"); await flush();
  await env.DB.prepare("UPDATE config SET value = ? WHERE key = 'wake_requested_at'").bind(String(Date.now() - 6 * 60_000)).run();
  assert.equal((await (await helperPoll(env, key)).json()).wake, false);
});

test("wake: strangers can't trigger it", async () => {
  const env = makeEnv(); await register(env);
  await sync(env, { wake_mac: "11:22:33:44:55:66" }); await offline(env);
  env.sent.length = 0;
  await tg(env, "/wakesetup", { chat: 7 }); await tg(env, "/wake", { chat: 7 }); await flush();
  assert.equal(env.sent.length, 0);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { await fn(); console.log("ok  ", name); }
  catch (e) { failed++; console.log("FAIL", name, "\n", e); }
}
console.log(failed ? `${failed} failed` : `all ${tests.length} passed`);
process.exit(failed ? 1 : 0);
