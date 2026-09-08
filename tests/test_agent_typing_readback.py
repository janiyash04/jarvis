"""Typing must be confirmed by reading the screen back, not assumed."""
import sys, types, unittest
from agent.gateway import AuthorizationDecision, ToolGateway, default_verifier
from agent.ledger import ActionState, ExecutionLedger
from agent import catalog

def fake_ocr(text):
    mod = types.ModuleType("ocr_tools")
    mod.read_screen_text = lambda: text
    sys.modules["ocr_tools"] = mod

class TypedTextVerificationTests(unittest.TestCase):
    def tearDown(self):
        sys.modules.pop("ocr_tools", None)

    def test_typing_tools_declare_a_readback_check(self):
        for name in ("keyboard.type", "ui.run_steps"):
            self.assertEqual(catalog.get(name).verification, "typed_text", name)

    def test_text_found_on_screen_verifies(self):
        fake_ocr("Answer: 5 submitted")
        performed, ev = default_verifier(catalog.get("keyboard.type"), {"text": "5"}, "ok")
        self.assertTrue(performed); self.assertTrue(ev["verified"])

    def test_text_absent_fails_verification(self):
        fake_ocr("Answer:  (empty)")
        performed, ev = default_verifier(catalog.get("keyboard.type"), {"text": "42"}, "ok")
        self.assertTrue(performed); self.assertFalse(ev["verified"])
        self.assertIn("not on screen", ev["message"])

    def test_step_plan_typing_is_extracted_and_checked(self):
        fake_ocr("the box now shows 5")
        plan = '[{"action":"click","x":10,"y":20},{"action":"type","text":"5"}]'
        performed, ev = default_verifier(catalog.get("ui.run_steps"), {"steps_json": plan}, "ok")
        self.assertTrue(performed); self.assertTrue(ev["verified"])

    def test_plan_that_typed_nothing_is_not_verified(self):
        fake_ocr("nothing here")
        plan = '[{"action":"type","text":"5"}]'
        performed, ev = default_verifier(catalog.get("ui.run_steps"), {"steps_json": plan}, "ok")
        self.assertFalse(ev["verified"])

    def test_unverified_typing_becomes_partial_not_success(self):
        fake_ocr("box is still empty")
        gw = ToolGateway(resolver=lambda s: (lambda **k: "typed"),
                         authorizer=lambda s,a: AuthorizationDecision(True))
        led = ExecutionLedger()
        rec = gw.execute("keyboard.type", {"text": "5"}, led)
        self.assertEqual(rec.state, ActionState.PARTIAL)
        self.assertFalse(rec.proves_completion)

    def test_verified_typing_proves_completion(self):
        fake_ocr("the answer 5 is in the box")
        gw = ToolGateway(resolver=lambda s: (lambda **k: "typed"),
                         authorizer=lambda s,a: AuthorizationDecision(True))
        led = ExecutionLedger()
        rec = gw.execute("keyboard.type", {"text": "5"}, led)
        self.assertEqual(rec.state, ActionState.VERIFIED)
        self.assertTrue(rec.proves_completion)

    def test_ocr_unavailable_is_reported_not_assumed_good(self):
        sys.modules.pop("ocr_tools", None)
        mod = types.ModuleType("ocr_tools")
        def boom(): raise RuntimeError("rapidocr missing")
        mod.read_screen_text = boom
        sys.modules["ocr_tools"] = mod
        performed, ev = default_verifier(catalog.get("keyboard.type"), {"text": "5"}, "ok")
        self.assertFalse(performed)
        self.assertIn("unavailable", ev["reason"])

if __name__ == "__main__":
    unittest.main()
