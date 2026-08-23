import unittest

from core import Result, ResultStatus, VerificationResult, VerificationStatus


class StructuredResultTests(unittest.TestCase):
    def test_success_preserves_verification_evidence(self):
        verification = VerificationResult(
            status=VerificationStatus.VERIFIED,
            verified=True,
            evidence={"window_visible": True},
        )

        result = Result.success("Dashboard is visible.", verification=verification)

        self.assertIs(result.status, ResultStatus.SUCCESS)
        self.assertTrue(result.verification.verified)
        self.assertTrue(result.verification.evidence["window_visible"])

    def test_failure_requires_machine_readable_error_code(self):
        result = Result.failed(
            "The window could not be restored.",
            error_code="WINDOW_RESTORE_FAILED",
            error_details="Mock backend failure",
        )

        self.assertIs(result.status, ResultStatus.FAILED)
        self.assertEqual(result.error_code, "WINDOW_RESTORE_FAILED")


if __name__ == "__main__":
    unittest.main()

