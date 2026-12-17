"""Validation and escaping helpers for values that end up in generated code.

The playground renders request values (agent name, model id, system prompt,
MCP and Knowledge Base settings) into a Dockerfile, Python modules and a
requirements.txt that are then built and run under the platform's roles.
Those values are data and must never be able to become an instruction or a
statement, so:

- request models reject values outside an allowlist (`validate_agent_name`,
  `validate_model_id`), and
- the generator emits every value either as a Python literal (`py_literal`),
  as an identifier built from an allowlist (`to_identifier`) or as sanitised
  comment text (`comment_text`).

All patterns are matched with `fullmatch`, because `$` in `re.match` also
matches before a trailing newline.
"""
import keyword
import math
import re
from typing import Any, Optional, Set

AGENT_NAME_MAX_LENGTH = 100
MODEL_ID_MAX_LENGTH = 256

# Letters and digits of any script (Korean names are common), underscore,
# space, dot, hyphen and parentheses. No quotes, backslashes, braces or
# control characters, and the only whitespace is the plain space.
_AGENT_NAME_RE = re.compile(r"\w[\w .()\-]{0,%d}" % (AGENT_NAME_MAX_LENGTH - 1))

# Bedrock model ids, inference profile ids and their ARNs, for example
# "us.anthropic.claude-sonnet-4-20250514-v1:0" or
# "arn:aws:bedrock:us-east-1:111122223333:inference-profile/us.anthropic...".
_MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-]{0,%d}" % (MODEL_ID_MAX_LENGTH - 1))

# Container image references: registry/repository[:tag][@sha256:digest].
_IMAGE_URI_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\-]{0,511}")

# Names importable from strands_tools.
_TOOL_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

_COMMENT_UNSAFE_RE = re.compile(r"[^\w .()\-]")
_IDENTIFIER_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_]")
_IMAGE_TAG_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_.\-]")


def validate_agent_name(value: str) -> str:
    """Return the agent name if it matches the allowlist, else raise ValueError."""
    if not isinstance(value, str) or not _AGENT_NAME_RE.fullmatch(value):
        raise ValueError(
            "name must be 1-%d characters, start with a letter or digit, and contain "
            "only letters, digits, spaces and . _ - ( )" % AGENT_NAME_MAX_LENGTH
        )
    return value


def validate_model_id(value: str) -> str:
    """Return the model id if it looks like a Bedrock model id, else raise ValueError."""
    if not isinstance(value, str) or not _MODEL_ID_RE.fullmatch(value):
        raise ValueError(
            "llm_model_id must be a Bedrock model id, inference profile id or ARN "
            "(letters, digits and . _ : / - only, at most %d characters)" % MODEL_ID_MAX_LENGTH
        )
    return value


def validate_image_uri(value: str) -> str:
    """Return the image reference if it is a plain image URI, else raise ValueError."""
    if not isinstance(value, str) or not _IMAGE_URI_RE.fullmatch(value):
        raise ValueError("base image URI contains characters that are not allowed in an image reference")
    return value


def validate_tool_name(value: str) -> str:
    """Return the tool name if it is a plain Python identifier, else raise ValueError."""
    if not isinstance(value, str) or not _TOOL_NAME_RE.fullmatch(value) or keyword.iskeyword(value):
        raise ValueError("tool name must be a Python identifier")
    return value


def comment_text(value: Any, max_length: int = 100) -> str:
    """Make a value safe to show inside a one-line comment or a docstring.

    Everything outside the agent name allowlist becomes "_", so the result can
    neither end the line nor close a string.
    """
    return _COMMENT_UNSAFE_RE.sub("_", str(value))[:max_length]


def image_tag_text(value: Any, max_length: int = 128) -> str:
    """Reduce a value to the characters allowed in a container image tag."""
    return _IMAGE_TAG_UNSAFE_RE.sub("-", str(value))[:max_length]


def to_identifier(
    value: Any,
    fallback: Any = "item",
    used: Optional[Set[str]] = None,
    max_length: int = 48,
) -> str:
    """Build an ASCII identifier suffix from a display name.

    The result contains only [A-Za-z0-9_]. It is meant to be appended to a
    fixed prefix (for example ``_mcp_`` or ``retrieve_from_``), so it may start
    with a digit. If the name has no ASCII letter or digit (for example a
    Korean name), the fallback is used instead. When `used` is given, the
    result is made unique within that set and added to it.
    """
    def clean(raw: Any) -> str:
        return _IDENTIFIER_UNSAFE_RE.sub("_", str(raw or ""))[:max_length]

    ident = clean(value)
    if not re.search(r"[A-Za-z0-9]", ident):
        ident = clean(fallback)
    if not re.search(r"[A-Za-z0-9]", ident):
        ident = "item"

    if used is not None:
        base, counter = ident, 2
        while ident in used:
            ident = "%s_%d" % (base, counter)
            counter += 1
        used.add(ident)
    return ident


def py_literal(value: Any) -> str:
    """Render a value as Python source for a literal of the same value.

    Only None, bool, int, finite float, str, and lists and dicts of those are
    accepted. Strings go through ``repr``, which escapes quotes, backslashes
    and control characters, so the value cannot leave its literal whatever it
    contains.
    """
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return int.__repr__(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite numbers cannot be written to generated code")
        return float.__repr__(value)
    if isinstance(value, str):
        return str.__repr__(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(py_literal(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(
            "%s: %s" % (py_literal(key), py_literal(item)) for key, item in value.items()
        ) + "}"
    raise TypeError("cannot write a value of type %s to generated code" % type(value).__name__)
