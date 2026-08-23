from pathlib import Path
import unittest

from prompts import PromptComposer


class PromptComposerTests(unittest.TestCase):
    def setUp(self):
        self.composer = PromptComposer(Path(__file__).parents[1] / "prompts")

    def test_general_request_uses_only_base_layers(self):
        layers = self.composer.select("Tell me a joke")
        self.assertIn("identity.md", layers)
        self.assertIn("security_policy.md", layers)
        self.assertNotIn("vision_policy.md", layers)
        self.assertNotIn("memory_policy.md", layers)
        self.assertNotIn("planner.md", layers)

    def test_action_memory_and_vision_select_relevant_layers(self):
        layers = self.composer.select(
            "Look at the screen and remember this project, then open Notepad"
        )
        self.assertIn("planner.md", layers)
        self.assertIn("tool_policy.md", layers)
        self.assertIn("memory_policy.md", layers)
        self.assertIn("vision_policy.md", layers)

    def test_composed_prompt_has_named_boundaries(self):
        prompt = self.composer.compose("open the camera")
        self.assertIn("## identity", prompt)
        self.assertIn("## tool_policy", prompt)
        self.assertIn("## vision_policy", prompt)

    def test_all_required_layer_files_exist(self):
        expected = {
            "identity.md",
            "conversation.md",
            "planner.md",
            "tool_policy.md",
            "memory_policy.md",
            "security_policy.md",
            "voice_style.md",
            "vision_policy.md",
            "response_format.md",
        }
        self.assertEqual(
            {path.name for path in (Path(__file__).parents[1] / "prompts").glob("*.md")},
            expected,
        )


if __name__ == "__main__":
    unittest.main()
