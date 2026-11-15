"""Missing optional classification credentials must not prevent format checks."""

import importlib.util
from pathlib import Path
import types
import unittest
from unittest.mock import patch


class OptionalClassificationTests(unittest.TestCase):
    def load_module(self, key, base):
        path = Path(__file__).resolve().parents[1] / "services" / "paper_detect" / "Classification_detect.py"
        spec = importlib.util.spec_from_file_location("services.paper_detect.optional_classification_test", path)
        module = importlib.util.module_from_spec(spec)
        config = types.SimpleNamespace(CLASSIFICATION_API_KEY=key, CLASSIFICATION_BASE_URL=base)
        with patch.dict("sys.modules", {"services.paper_detect.config_api": config}), \
                patch("openai.OpenAI") as client:
            spec.loader.exec_module(module)
        return module, client

    def test_missing_configuration_does_not_initialize_external_client(self):
        for key, base in [("", ""), ("offline-key", ""), (None, "https://example.invalid")]:
            with self.subTest(key=key, base=base):
                module, client = self.load_module(key, base)
                client.assert_not_called()
                self.assertIsNone(module.client)
                self.assertIn("error", module.detect_classification({})["Classification"])

    def test_configured_client_is_still_initialized(self):
        module, client = self.load_module("offline-key", "https://example.invalid")
        client.assert_called_once_with(api_key="offline-key", base_url="https://example.invalid")
        self.assertIsNotNone(module.client)


if __name__ == "__main__":
    unittest.main()
