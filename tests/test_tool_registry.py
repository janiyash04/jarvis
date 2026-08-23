import time
import unittest

from core.result import ResultStatus, VerificationResult, VerificationStatus
from tools import (
    CancellationToken,
    DuplicateToolError,
    PermissionLevel,
    ToolMetadata,
    ToolRegistry,
    VerificationStrategy,
)


def metadata(name="test.echo", **overrides):
    values = dict(
        name=name,
        description="Test tool",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        timeout_seconds=1,
    )
    values.update(overrides)
    return ToolMetadata(**values)


class ToolRegistryTests(unittest.TestCase):
    def test_register_execute_verify_and_history(self):
        registry = ToolRegistry(history_limit=2)
        registry.register(
            metadata(verification_strategy=VerificationStrategy.RETURN_VALUE),
            lambda text: f"echo:{text}",
            verifier=lambda arguments, raw: VerificationResult(
                VerificationStatus.VERIFIED, raw == "echo:hello", "matched"
            ),
        )
        result = registry.execute("test.echo", text="hello")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertTrue(result.verification.verified)
        self.assertEqual(registry.history(), (result,))
        self.assertIn("duration_ms", result.as_dict())

    def test_duplicate_registration_is_rejected(self):
        registry = ToolRegistry()
        registry.register(metadata(), lambda: "ok")
        with self.assertRaises(DuplicateToolError):
            registry.register(metadata(), lambda: "other")

    def test_permission_is_enforced_at_execution_boundary(self):
        registry = ToolRegistry()
        registry.register(
            metadata(permission=PermissionLevel.SENSITIVE), lambda: "secret"
        )
        result = registry.execute("test.echo", allowed_permissions={PermissionLevel.SAFE})
        self.assertEqual(result.status, ResultStatus.FAILED)
        self.assertEqual(result.error_code, "PERMISSION_DENIED")

    def test_pre_cancelled_execution_does_not_call_tool(self):
        called = []
        registry = ToolRegistry()
        registry.register(metadata(), lambda: called.append(True))
        token = CancellationToken()
        token.cancel()
        result = registry.execute("test.echo", cancellation_token=token)
        self.assertEqual(result.status, ResultStatus.CANCELLED)
        self.assertEqual(called, [])

    def test_timeout_is_structured_and_recorded(self):
        registry = ToolRegistry()
        registry.register(metadata(timeout_seconds=0.01), lambda: time.sleep(0.04))
        result = registry.execute("test.echo")
        self.assertEqual(result.status, ResultStatus.FAILED)
        self.assertTrue(result.timed_out)
        self.assertTrue(result.cancellation_requested)
        self.assertEqual(result.error_code, "TIMEOUT")
        self.assertEqual(registry.history(), (result,))

    def test_unverified_success_becomes_partial(self):
        registry = ToolRegistry()
        registry.register(
            metadata(), lambda: "started",
            verifier=lambda arguments, raw: VerificationResult(
                VerificationStatus.NOT_VERIFIED, False, "not observed"
            ),
        )
        result = registry.execute("test.echo")
        self.assertEqual(result.status, ResultStatus.PARTIAL)

    def test_sensitive_history_redacts_returned_data(self):
        registry = ToolRegistry()
        registry.register(
            metadata(permission=PermissionLevel.SENSITIVE), lambda: "private text"
        )
        result = registry.execute("test.echo")
        self.assertEqual(result.data["legacy_output"], "private text")
        self.assertEqual(registry.history()[0].data, {"redacted": True})
        self.assertNotIn("private text", registry.history()[0].message)

    def test_history_is_bounded(self):
        registry = ToolRegistry(history_limit=2)
        registry.register(metadata(), lambda value: value)
        for value in ("one", "two", "three"):
            registry.execute("test.echo", value=value)
        self.assertEqual(len(registry.history()), 2)
        self.assertEqual(
            [item.data["legacy_output"] for item in registry.history()],
            ["two", "three"],
        )


if __name__ == "__main__":
    unittest.main()
