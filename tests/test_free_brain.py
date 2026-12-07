"""free_brain: the zero-cost OpenAI-compatible fallback brains (2026-10-08)."""

import json
import os
import unittest
from unittest import mock

import free_brain
from agent.ledger import ActionState
from agent.loop import ToolCall, ToolOutcome


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class Recorder:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        import copy
        self.calls.append({"url": url, "headers": headers, "json": copy.deepcopy(json)})
        return self.responses.pop(0)


TOOLS = [
    {"name": "app.open", "description": "Open an application by name.",
     "parameters": {"type": "object", "properties": {"app_name": {"type": "string"}}, "required": ["app_name"]}},
    {"name": "memory.recall", "description": "Recall remembered facts.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
]

PROVIDER = free_brain.FreeProvider("test", "https://example.invalid/v1", "TEST_FREE_KEY", "m")


class ClientTests(unittest.TestCase):
    def setUp(self):
        os.environ["TEST_FREE_KEY"] = "k"

    def test_tool_call_round_trip_keeps_openai_message_contract(self):
        post = Recorder(
            FakeResponse(200, {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "app__open", "arguments": "{\"app_name\": \"notepad\"}"}}
            ]}, "finish_reason": "tool_calls"}]}),
            FakeResponse(200, {"choices": [{"message": {"content": "<think>x</think>Opened Notepad."}}]}),
        )
        client = free_brain.OpenAICompatModelClient(PROVIDER, system_instruction="sys",
                                                    history=[("user", "hi"), ("model", "hello")], post=post)
        turn = client.send("open notepad", tools=TOOLS)
        self.assertEqual(turn.tool_calls[0].name, "app.open")  # dotted name restored
        self.assertEqual(turn.tool_calls[0].arguments, {"app_name": "notepad"})
        sent_names = [t["function"]["name"] for t in post.calls[0]["json"]["tools"]]
        self.assertIn("app__open", sent_names)
        self.assertEqual(post.calls[0]["headers"]["Authorization"], "Bearer k")
        roles = [m["role"] for m in post.calls[0]["json"]["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])

        outcome = ToolOutcome(call=turn.tool_calls[0], state=ActionState.VERIFIED,
                              message="opened", verified=True)
        final = client.send("open notepad", tool_results=[outcome], tools=TOOLS)
        self.assertEqual(final.text, "Opened Notepad.")
        messages = post.calls[1]["json"]["messages"]
        self.assertEqual(messages[-2]["role"], "assistant")
        self.assertEqual(messages[-2]["tool_calls"][0]["id"], "c1")
        self.assertEqual(messages[-1]["role"], "tool")
        self.assertEqual(messages[-1]["tool_call_id"], "c1")
        self.assertTrue(json.loads(messages[-1]["content"])["verified"])

    def test_every_tool_call_id_gets_an_answer_even_if_refused_upstream(self):
        post = Recorder(
            FakeResponse(200, {"choices": [{"message": {"content": "", "tool_calls": [
                {"id": "a", "function": {"name": "app__open", "arguments": "{}"}},
                {"id": "b", "function": {"name": "app__open", "arguments": "{}"}},
            ]}}]}),
            FakeResponse(200, {"choices": [{"message": {"content": "ok"}}]}),
        )
        client = free_brain.OpenAICompatModelClient(PROVIDER, post=post)
        turn = client.send("x", tools=TOOLS)
        only_first = ToolOutcome(call=turn.tool_calls[0], state=ActionState.FAILED, message="nope")
        client.send("x", tool_results=[only_first], tools=TOOLS)
        tool_msgs = [m for m in post.calls[1]["json"]["messages"] if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["a", "b"])

    def test_http_errors_carry_the_status_code(self):
        post = Recorder(FakeResponse(429, {"error": "rate limit"}))
        client = free_brain.OpenAICompatModelClient(PROVIDER, post=post)
        with self.assertRaises(free_brain.FreeProviderError) as ctx:
            client.send("x")
        self.assertTrue(str(ctx.exception).startswith("429"))

    def test_client_never_executes_tools(self):
        # The client only *reports* calls; the module must not import the gateway.
        self.assertFalse(hasattr(free_brain, "gateway"))


class SelectionAndCooldownTests(unittest.TestCase):
    def test_budget_keeps_most_relevant_tools(self):
        many = TOOLS + [
            {"name": f"misc.t{i}", "description": "Unrelated widget thing " * 20,
             "parameters": {"type": "object", "properties": {}}}
            for i in range(30)
        ]
        chosen = free_brain.select_tools(many, "please open the notepad application", 400)
        names = [t["name"] for t in chosen]
        self.assertIn("app.open", names)
        self.assertLess(len(chosen), len(many))

    def test_no_budget_sends_everything(self):
        self.assertEqual(len(free_brain.select_tools(TOOLS, "x", None)), len(TOOLS))

    def test_cooldowns(self):
        free_brain.reset_cooldowns()
        self.assertEqual(free_brain.mark_failure("p", "429 rate limit per minute", now=0), 65.0)
        self.assertEqual(free_brain.mark_failure("p", "429 daily limit reached", now=0), 3 * 3600.0)
        self.assertGreater(free_brain.mark_failure("p", "401 unauthorized", now=0), 1e6)
        self.assertEqual(free_brain.mark_failure("p", "weird", now=0), 0.0)
        free_brain.reset_cooldowns()

    def test_only_keyed_providers_are_available(self):
        free_brain.reset_cooldowns()
        with mock.patch.dict(os.environ, {"FREE_LLM_CHAIN": "groq,cerebras", "GROQ_API_KEY": "g",
                                          "CEREBRAS_API_KEY": "", "GROQ_MODEL": "custom"}):
            names = [(p.name, p.model) for p in free_brain.available()]
        self.assertEqual(names, [("groq", "custom")])

    def test_catalogue_names_are_reversible(self):
        from agent import catalog
        for spec in catalog.all_specs():
            safe = free_brain.safe_tool_name(spec.name)
            self.assertRegex(safe, r"^[a-zA-Z0-9_-]{1,64}$")
            self.assertEqual(safe.replace("__", "."), spec.name.replace("_", "_"))


if __name__ == "__main__":
    unittest.main()
