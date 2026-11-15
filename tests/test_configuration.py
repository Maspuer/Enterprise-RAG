import os
import unittest
from unittest.mock import patch
from backend import config


class ConfigurationTests(unittest.TestCase):
    def test_bad_numbers_are_rejected_without_echoing_values(self):
        for raw in ("-1", "0", "NaN", "Infinity", "secret-credential"):
            with self.subTest(raw=raw), patch.dict(os.environ, {"TEST_LIMIT": raw}):
                with self.assertRaises(ValueError) as error:
                    config.env_number("TEST_LIMIT", 10, integer=False)
                self.assertIn("TEST_LIMIT", str(error.exception))
                self.assertNotIn("secret-credential", str(error.exception))

    def test_integer_and_overlap_boundaries(self):
        with patch.dict(os.environ, {"TEST_LIMIT": "1.5"}):
            with self.assertRaises(ValueError):
                config.env_number("TEST_LIMIT", 10)
        with patch.dict(os.environ, {"TEST_LIMIT": "0"}):
            self.assertEqual(config.env_number("TEST_LIMIT", 10, minimum=0), 0)
        with patch.multiple(config, CHUNK_SIZE=100, CHUNK_OVERLAP=100):
            with self.assertRaisesRegex(ValueError, "CHUNK_OVERLAP"):
                config.validate_config()

    def test_rank_mode_and_blank_model_are_rejected(self):
        for changes in ({"RETRIEVAL_TOP_K": 3, "RERANK_FINAL_K": 5},
                        {"RAG_MODE": "typo"}, {"DEEPSEEK_MODEL": " "}):
            with self.subTest(changes=changes), patch.multiple(config, **changes):
                with self.assertRaises(ValueError):
                    config.validate_config()

    def test_model_endpoint_is_validated_without_exposing_credentials(self):
        for url in ("ftp://example.org", "https://user:secret@example.org", "https://example.org?key=secret",
                    "https://example.org:bad", "missing-host"):
            with self.subTest(url=url), patch.object(config, "DEEPSEEK_BASE_URL", url):
                with self.assertRaises(ValueError) as error:
                    config.validate_config()
                self.assertNotIn("secret", str(error.exception))
        with patch.object(config, "DEEPSEEK_BASE_URL", "http://localhost:9000/v1"):
            config.validate_config()
