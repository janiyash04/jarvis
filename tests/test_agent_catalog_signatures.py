"""Every catalogue entry must match the function it actually calls.

This is the test that should have existed from the start. The catalogue was
written from memory rather than from the real signatures, and 37 of 118 tools
were silently uncallable as a result. Two of them mattered enormously:

    ui.run_steps   declared "steps";   the function takes "steps_json"
                   -> every call raised TypeError. The muscle executor -- the
                      one tool built for "fill in this form" -- had never
                      worked a single time.

    keyboard.type  never exposed "target_window". type_text refuses to enter
                   characters without a verified window handle, so with the
                   parameter absent it always fell back to 0, always refused,
                   and always reported PARTIAL in 1ms. Mouse clicks landed and
                   typing never did -- exactly what the user observed on
                   2026-09-08: "i think your mouse click worked but the
                   keyboard didn't."

The audit is static (AST only, no imports), so it runs anywhere -- no
Windows, no pyaudio, no desktop.
"""

import ast
import pathlib
import unittest

from agent import catalog


ROOT = pathlib.Path(__file__).resolve().parent.parent


def signature_of(module: str, attribute: str):
    """Real (all_args, required_args) for a function, without importing it."""
    path = ROOT / (module.replace(".", "/") + ".py")
    if not path.exists():
        path = ROOT / module.replace(".", "/") / "__init__.py"
    if not path.exists():
        return None
    tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name != attribute:
                continue
            args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
            defaults = len(node.args.defaults)
            required = args[: len(args) - defaults] if defaults else list(args)
            return args, required
    return None


class CatalogueSignatureTests(unittest.TestCase):
    def test_every_tool_resolves_to_a_real_function(self):
        missing = [
            f"{spec.name} -> {spec.module}.{spec.attribute}"
            for spec in catalog.all_specs()
            if signature_of(spec.module, spec.attribute) is None
        ]
        self.assertEqual(missing, [], f"catalogue points at {len(missing)} missing functions")

    def test_no_declared_parameter_is_invented(self):
        """A name the function doesn't take is silently dropped by the
        validator, so the call arrives incomplete and raises TypeError."""
        wrong = []
        for spec in catalog.all_specs():
            signature = signature_of(spec.module, spec.attribute)
            if signature is None:
                continue
            real, _ = signature
            for declared in spec.parameters:
                if declared not in real:
                    wrong.append(
                        f"{spec.name}: declares {declared!r}, "
                        f"{spec.attribute} takes {real}"
                    )
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_every_required_argument_is_reachable_by_the_model(self):
        """If the function requires it and the schema doesn't offer it, the
        tool cannot be called successfully at all."""
        unreachable = []
        for spec in catalog.all_specs():
            signature = signature_of(spec.module, spec.attribute)
            if signature is None:
                continue
            _, required = signature
            for argument in required:
                if argument not in spec.parameters:
                    unreachable.append(f"{spec.name}: cannot supply {argument!r}")
        self.assertEqual(unreachable, [], "\n".join(unreachable))

    def test_declared_required_set_is_satisfiable(self):
        for spec in catalog.all_specs():
            for name in spec.required:
                self.assertIn(
                    name, spec.parameters,
                    f"{spec.name} marks {name!r} required but never declares it",
                )


class TheTwoThatBrokeTheSessionTests(unittest.TestCase):
    def test_ui_run_steps_takes_steps_json(self):
        spec = catalog.get("ui.run_steps")
        self.assertIn("steps_json", spec.parameters)
        self.assertIn("steps_json", spec.required)
        self.assertNotIn("steps", spec.parameters)

    def test_keyboard_type_can_be_given_a_verified_window_handle(self):
        # Without this the function refuses to type anything, which is the
        # correct safety behaviour -- the catalogue was simply making it
        # impossible to satisfy.
        spec = catalog.get("keyboard.type")
        self.assertIn("target_window", spec.parameters)
        self.assertEqual(spec.parameters["target_window"], "integer")

    def test_window_active_exists_to_supply_that_handle(self):
        self.assertIsNotNone(catalog.get("window.active"))

    def test_mouse_drag_uses_the_real_coordinate_names(self):
        spec = catalog.get("mouse.drag")
        for name in ("start_x", "start_y", "end_x", "end_y"):
            self.assertIn(name, spec.parameters)


if __name__ == "__main__":
    unittest.main()
