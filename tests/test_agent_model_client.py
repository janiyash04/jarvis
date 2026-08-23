"""Response parsing, including the shape that produced the SDK warning in
this project's own logs (function_call parts with no text).

These use lightweight stand-ins for the SDK objects, so no network, no API
key and no google-genai install are required.
"""

import unittest

from agent.model_client import parse_response


class _Part:
    def __init__(self, text=None, function_call=None):
        self.text = text
        self.function_call = function_call


class _Call:
    def __init__(self, name, args=None, id=None):
        self.name = name
        self.args = args
        self.id = id


class _Candidate:
    def __init__(self, parts, finish_reason=None):
        self.content = type("C", (), {"parts": parts})()
        self.finish_reason = finish_reason


class _Response:
    def __init__(self, candidates=(), text=None):
        self.candidates = list(candidates)
        if text is not None:
            self.text = text


class ResponseParsingTests(unittest.TestCase):
    def test_plain_text_response(self):
        response = _Response([_Candidate([_Part(text="Paris.")])])
        turn = parse_response(response)
        self.assertEqual(turn.text, "Paris.")
        self.assertFalse(turn.wants_tools)

    def test_function_call_parts_are_not_lost(self):
        # The exact logged case: two function_call parts, no text. Reading
        # response.text alone would report an empty turn and the tool calls
        # would vanish.
        response = _Response([
            _Candidate([
                _Part(function_call=_Call("app.open", {"app_name": "Chrome"})),
                _Part(function_call=_Call("camera.open", {})),
            ])
        ])
        turn = parse_response(response)
        self.assertTrue(turn.wants_tools)
        self.assertEqual(len(turn.tool_calls), 2)
        self.assertEqual(turn.tool_calls[0].name, "app.open")
        self.assertEqual(turn.tool_calls[0].arguments, {"app_name": "Chrome"})
        self.assertEqual(turn.text, "")

    def test_mixed_text_and_tool_call(self):
        response = _Response([
            _Candidate([
                _Part(text="Opening it now."),
                _Part(function_call=_Call("app.open", {"app_name": "Chrome"})),
            ])
        ])
        turn = parse_response(response)
        self.assertEqual(turn.text, "Opening it now.")
        self.assertTrue(turn.wants_tools)

    def test_json_string_arguments_are_parsed(self):
        response = _Response([
            _Candidate([_Part(function_call=_Call("app.open",
                                                  '{"app_name": "Chrome"}'))])
        ])
        turn = parse_response(response)
        self.assertEqual(turn.tool_calls[0].arguments, {"app_name": "Chrome"})

    def test_unparseable_arguments_degrade_to_empty(self):
        response = _Response([
            _Candidate([_Part(function_call=_Call("app.open", "not json"))])
        ])
        turn = parse_response(response)
        self.assertEqual(turn.tool_calls[0].arguments, {})

    def test_nameless_function_call_is_ignored(self):
        response = _Response([
            _Candidate([_Part(function_call=_Call(None, {}))])
        ])
        turn = parse_response(response)
        self.assertFalse(turn.wants_tools)

    def test_legacy_response_shape_falls_back_to_text(self):
        response = _Response([], text="Hello.")
        turn = parse_response(response)
        self.assertEqual(turn.text, "Hello.")

    def test_empty_response_is_empty_not_an_error(self):
        turn = parse_response(_Response([]))
        self.assertEqual(turn.text, "")
        self.assertFalse(turn.wants_tools)


if __name__ == "__main__":
    unittest.main()
