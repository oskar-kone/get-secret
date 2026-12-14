"""A tiny YAML-subset parser for reading scalar values out of block mappings.

It lets the secret broker read a ``sops``-decrypted ``secrets.enc.yaml``
in-process, with no external dependency. It is deliberately NOT a general YAML
implementation.

Supported, because that is all a secrets file needs:

* nested block mappings (``key:`` then indented children);
* scalar leaf values: plain, single-quoted, or double-quoted strings;
* ``#`` comments and blank lines;
* the ``---`` document-start marker (ignored).

Explicitly NOT supported (a secrets file does not use them, and silently
mishandling them would be worse than failing):

* block or flow sequences (``- item`` / ``[a, b]``);
* flow mappings (``{a: 1}``);
* multi-line / folded scalars (``|``, ``>``);
* anchors, aliases, tags, multiple documents.

A line that looks like an unsupported construct raises :class:`YamlError`
rather than being quietly dropped, so a malformed or unexpected secrets file is
a loud error instead of a missing secret.

Typical use::

    from get_secret import parse_simple_yaml, yaml_get
    data = parse_simple_yaml(decrypted_text)
    value = yaml_get(data, ["example-service", "client_secret"])

``parse_simple_yaml`` returns nested ``dict[str, object]`` where every leaf is a
``str`` (scalars are kept as strings; this module does not coerce numbers or
booleans, since secret values are opaque strings). ``yaml_get`` walks a key path
and returns the leaf string, or ``None`` if any key is missing or the path does
not end at a scalar.
"""

from __future__ import annotations

from typing import cast

__all__ = ["YamlError", "parse_simple_yaml", "yaml_get"]


class YamlError(ValueError):
    """Raised when the input is outside the supported YAML subset."""


# Value markers that this parser refuses, because supporting them half-way would
# be more dangerous than rejecting them outright.
_FLOW_STARTS = ("[", "{", "&", "*", "!", "|", ">")


def _strip_comment(text: str) -> str:
    """Remove a trailing ``#`` comment from an unquoted scalar.

    A ``#`` only starts a comment when preceded by whitespace (or at the start),
    matching YAML. Inside a quoted scalar the caller does not call this, so we
    need not track quotes here.
    """
    out: list[str] = []
    prev_space = True  # start-of-value counts as preceded by space
    for ch in text:
        if ch == "#" and prev_space:
            break
        out.append(ch)
        prev_space = ch in (" ", "\t")
    return "".join(out)


def _parse_scalar(raw: str) -> str:
    """Parse a scalar value token into its string value.

    Handles single- and double-quoted forms (with the usual quote-escaping) and
    plain scalars (with trailing comment stripped). Returns the empty string for
    an empty plain scalar. Rejects flow/sequence/block-scalar indicators.
    """
    token = raw.strip()
    if token == "":
        return ""
    if token[0] == '"':
        return _parse_double_quoted(token)
    if token[0] == "'":
        return _parse_single_quoted(token)
    if token[0] in _FLOW_STARTS:
        raise YamlError(f"unsupported YAML value: {raw!r}")
    value = _strip_comment(token).strip()
    # ``~`` and ``null`` are YAML null; represent as empty string so callers
    # treating "missing" and "null" alike keep working.
    if value in ("~", "null", "Null", "NULL"):
        return ""
    return value


def _parse_double_quoted(token: str) -> str:
    """Parse a ``"..."`` scalar, honoring ``\\`` escapes for ``"`` and ``\\``."""
    out: list[str] = []
    i = 1
    n = len(token)
    while i < n:
        ch = token[i]
        if ch == "\\" and i + 1 < n:
            nxt = token[i + 1]
            out.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
            i += 2
            continue
        if ch == '"':
            return "".join(out)
        out.append(ch)
        i += 1
    raise YamlError(f"unterminated double-quoted scalar: {token!r}")


def _parse_single_quoted(token: str) -> str:
    """Parse a ``'...'`` scalar; ``''`` is a literal single quote (YAML rule)."""
    out: list[str] = []
    i = 1
    n = len(token)
    while i < n:
        ch = token[i]
        if ch == "'":
            if i + 1 < n and token[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out)
        out.append(ch)
        i += 1
    raise YamlError(f"unterminated single-quoted scalar: {token!r}")


def _indent_of(line: str) -> int:
    """Return the number of leading spaces. Tabs for indentation are rejected."""
    n = 0
    for ch in line:
        if ch == " ":
            n += 1
        elif ch == "\t":
            raise YamlError("tabs are not allowed for indentation")
        else:
            break
    return n


def _split_key_value(content: str) -> tuple[str, str]:
    """Split a ``key: value`` line into (key, rest-after-colon).

    The key may be quoted. ``rest`` is everything after the first structural
    colon and may be empty (a mapping header) or a scalar.
    """
    if content[0] in ("'", '"'):
        quote = content[0]
        end = content.find(quote, 1)
        if end == -1:
            raise YamlError(f"unterminated quoted key: {content!r}")
        key = _parse_scalar(content[: end + 1])
        after = content[end + 1 :].lstrip()
        if not after.startswith(":"):
            raise YamlError(f"expected ':' after quoted key: {content!r}")
        return key, after[1:].strip()
    # Plain key: split on the first ": " or a trailing ":".
    idx = _find_key_colon(content)
    if idx == -1:
        raise YamlError(f"not a mapping entry (no ':'): {content!r}")
    key = content[:idx].strip()
    rest = content[idx + 1 :].strip()
    return key, rest


def _find_key_colon(content: str) -> int:
    """Index of the colon that separates a plain key from its value.

    A colon ends the key when it is the last character or is followed by
    whitespace (YAML's rule), so values containing ``:`` (like URLs) are safe.
    """
    for i, ch in enumerate(content):
        if ch == ":" and (i + 1 == len(content) or content[i + 1] in (" ", "\t")):
            return i
    return -1


def parse_simple_yaml(text: str) -> dict[str, object]:
    """Parse the supported YAML subset into nested dicts with string leaves.

    Raises:
        YamlError: on any construct outside the supported subset (sequences,
            flow collections, block scalars, tabs, bad indentation).
    """
    root: dict[str, object] = {}
    # Stack of (indent, mapping) frames; the first frame is the document root.
    stack: list[tuple[int, dict[str, object]]] = [(-1, root)]

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip("\n")
        stripped = line.strip()
        if stripped == "" or stripped.startswith("#") or stripped == "---":
            continue
        if stripped.startswith("- "):
            raise YamlError(f"line {lineno}: sequences are not supported")

        indent = _indent_of(line)
        # Pop frames that are deeper than or equal to this line's indent, so the
        # parent frame is the nearest shallower mapping.
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            raise YamlError(f"line {lineno}: bad indentation")
        parent = stack[-1][1]

        key, rest = _split_key_value(stripped)
        if key in parent:
            raise YamlError(f"line {lineno}: duplicate key {key!r}")
        if rest == "":
            # Mapping header: value is the indented block that follows.
            child: dict[str, object] = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _parse_scalar(rest)

    return root


def yaml_get(data: dict[str, object], path: list[str]) -> str | None:
    """Return the scalar string at *path* in *data*, or ``None``.

    ``None`` is returned when any key along the path is missing, or the path
    ends at a mapping rather than a scalar. An empty *path* returns ``None``.
    """
    if not path:
        return None
    node: object = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = cast("dict[str, object]", node)[key]
    return node if isinstance(node, str) else None
