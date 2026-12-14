"""Unit tests for get_secret.simpleyaml, the YAML-subset parser.

Stdlib only; no network. Focused on what the secret broker needs: reading
scalar leaves out of nested block mappings, as produced by ``sops --decrypt``.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

# Allow importing get_secret from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from get_secret import YamlError, parse_simple_yaml, yaml_get


class TestParse(unittest.TestCase):
    def test_flat_mapping(self):
        data = parse_simple_yaml("a: 1\nb: two\n")
        self.assertEqual(data, {"a": "1", "b": "two"})

    def test_nested_mapping(self):
        text = "example-service:\n  client_id: ID\n  client_secret: SECRET\n"
        data = parse_simple_yaml(text)
        self.assertEqual(data, {"example-service": {"client_id": "ID", "client_secret": "SECRET"}})

    def test_sops_metadata_block_coexists(self):
        text = (
            "example-service:\n"
            "  client_id: ID\n"
            "  client_secret: SECRET\n"
            "sops:\n"
            "  version: 3.9.0\n"
            "  lastmodified: '2026-10-16T00:00:00Z'\n"
        )
        data = parse_simple_yaml(text)
        self.assertEqual(yaml_get(data, ["example-service", "client_secret"]), "SECRET")
        self.assertEqual(yaml_get(data, ["sops", "version"]), "3.9.0")

    def test_comments_and_blank_lines_ignored(self):
        text = "# header\n\na: 1\n  # indented comment\nb: 2\n"
        self.assertEqual(parse_simple_yaml(text), {"a": "1", "b": "2"})

    def test_document_start_marker_ignored(self):
        self.assertEqual(parse_simple_yaml("---\na: 1\n"), {"a": "1"})

    def test_double_quoted_value(self):
        data = parse_simple_yaml('a: "hello world"\n')
        self.assertEqual(data["a"], "hello world")

    def test_double_quoted_escapes(self):
        data = parse_simple_yaml(r'a: "he said \"hi\" and \\back\\"' + "\n")
        self.assertEqual(data["a"], 'he said "hi" and \\back\\')

    def test_single_quoted_value_with_hash(self):
        # A '#' inside a quoted scalar is not a comment.
        data = parse_simple_yaml("a: 'pa#ss word'\n")
        self.assertEqual(data["a"], "pa#ss word")

    def test_single_quote_escaping(self):
        data = parse_simple_yaml("a: 'it''s fine'\n")
        self.assertEqual(data["a"], "it's fine")

    def test_trailing_comment_on_plain_scalar(self):
        data = parse_simple_yaml("a: value   # trailing\n")
        self.assertEqual(data["a"], "value")

    def test_hash_without_leading_space_is_literal(self):
        # Secrets like 'abc#def' (no space before #) keep the '#'.
        data = parse_simple_yaml("a: abc#def\n")
        self.assertEqual(data["a"], "abc#def")

    def test_value_containing_colon(self):
        # A URL-like value: the colon is not a key separator.
        data = parse_simple_yaml("url: https://example.com/path\n")
        self.assertEqual(data["url"], "https://example.com/path")

    def test_null_becomes_empty_string(self):
        self.assertEqual(parse_simple_yaml("a: null\n"), {"a": ""})
        self.assertEqual(parse_simple_yaml("a: ~\n"), {"a": ""})

    def test_quoted_key(self):
        data = parse_simple_yaml('"my key": value\n')
        self.assertEqual(data, {"my key": "value"})

    def test_deep_nesting(self):
        text = "a:\n  b:\n    c: deep\n"
        self.assertEqual(yaml_get(parse_simple_yaml(text), ["a", "b", "c"]), "deep")


class TestParseErrors(unittest.TestCase):
    def test_sequence_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml("a:\n  - item\n")

    def test_flow_value_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml("a: [1, 2]\n")

    def test_block_scalar_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml("a: |\n  text\n")

    def test_tab_indentation_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml("a:\n\tb: 1\n")

    def test_duplicate_key_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml("a: 1\na: 2\n")

    def test_unterminated_quote_rejected(self):
        with self.assertRaises(YamlError):
            parse_simple_yaml('a: "oops\n')


class TestYamlGet(unittest.TestCase):
    def setUp(self):
        self.data = parse_simple_yaml("top:\n  inner: V\nflat: F\n")

    def test_found(self):
        self.assertEqual(yaml_get(self.data, ["top", "inner"]), "V")
        self.assertEqual(yaml_get(self.data, ["flat"]), "F")

    def test_missing_key(self):
        self.assertIsNone(yaml_get(self.data, ["top", "nope"]))
        self.assertIsNone(yaml_get(self.data, ["nope"]))

    def test_path_ending_at_mapping_returns_none(self):
        self.assertIsNone(yaml_get(self.data, ["top"]))

    def test_empty_path_returns_none(self):
        self.assertIsNone(yaml_get(self.data, []))

    def test_descend_into_scalar_returns_none(self):
        self.assertIsNone(yaml_get(self.data, ["flat", "deeper"]))


if __name__ == "__main__":
    unittest.main()
