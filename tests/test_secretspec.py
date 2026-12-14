"""Unit tests for the age recipient lookup in get_secret.secretspec."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from get_secret import (  # noqa: E402
    age_recipient,
    age_recipient_configured,
    recipient_path,
    sops_env,
)


class TestAgeRecipient(unittest.TestCase):
    def _env(self, d: str, content: str | None = None, **extra: str) -> dict[str, str]:
        env = {"XDG_CONFIG_HOME": d, "HOME": d, **extra}
        if content is not None:
            path = recipient_path(env)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        return env

    def test_none_when_nothing_configured(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env(d)
            self.assertIsNone(age_recipient(env))
            self.assertFalse(age_recipient_configured(env))

    def test_reads_recipient_json(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env(d, '{"age": "age1abc"}')
            self.assertEqual(age_recipient(env), "age1abc")
            self.assertTrue(age_recipient_configured(env))

    def test_environment_wins_over_file(self):
        with tempfile.TemporaryDirectory() as d:
            env = self._env(d, '{"age": "age1file"}', SOPS_AGE_RECIPIENTS="age1env")
            self.assertEqual(age_recipient(env), "age1env")

    def test_malformed_file_counts_as_not_configured(self):
        for content in ("not json", "[]", '{"age": 5}', '{"age": ""}'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as d:
                self.assertIsNone(age_recipient(self._env(d, content)))

    def test_sops_env_passes_recipient(self):
        with tempfile.TemporaryDirectory() as d:
            out = sops_env(self._env(d, '{"age": "age1abc"}'))
            self.assertEqual(out["SOPS_AGE_RECIPIENTS"], "age1abc")

    def test_sops_env_without_recipient_sets_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertNotIn("SOPS_AGE_RECIPIENTS", sops_env(self._env(d)))


if __name__ == "__main__":
    unittest.main()
