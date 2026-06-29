# src/utils/input_validator.py
"""
Production-Grade Input Validation Layer — Y-Zero Workflow Builder

Layers (in order):
  1. Hard limits          — length, encoding, empty
  2. Content safety       — illegal / harmful content detection
  3. Scope guard          — out-of-scope non-workflow requests
  4. Complexity normalizer— JSON / design spec / ultra-long prompts → simplified LLM prompt
  5. Sanitizer            — strip injection attempts, trim whitespace, normalize unicode

All validators return a ValidationResult dataclass.
The middleware in main.py calls validate_input() which runs all layers.
"""

from __future__ import annotations
import json
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple
from .input_utils import (
    MAX_CHARS,
    MIN_CHARS,
    MAX_WORDS,
    LONG_PROMPT_WORDS,
    _COMPILED_ILLEGAL,
    _INJECTION_PATTERNS,
    _DESIGN_KEYWORDS,
    _JSON_OPEN,
    _JSON_CLOSE,
    _CATEGORY_MESSAGES,
    ValidationResult,
    ValidationStatus,
)


# ─────────────────────────────────────────────────────────────────────────────
# Layer 1 — Hard limits
# ─────────────────────────────────────────────────────────────────────────────

def _check_hard_limits(text: str) -> Optional[ValidationResult]:
    """Reject empty, too-short, or over-length inputs."""
    stripped = text.strip()

    if not stripped:
        return ValidationResult(
            status=ValidationStatus.REJECTED,
            cleaned_prompt="",
            rejection_reason="Please enter a workflow description before submitting.",
            rejection_code="EMPTY_INPUT",
        )

    if len(stripped) < MIN_CHARS:
        return ValidationResult(
            status=ValidationStatus.REJECTED,
            cleaned_prompt="",
            rejection_reason=f"Your message is too short. Please describe your workflow in at least {MIN_CHARS} characters.",
            rejection_code="TOO_SHORT",
        )

    if len(stripped) > MAX_CHARS:
        over_by = len(stripped) - MAX_CHARS
        return ValidationResult(
            status=ValidationStatus.REJECTED,
            cleaned_prompt="",
            rejection_reason=(
                f"Your message exceeds the {MAX_CHARS:,}-character limit by {over_by:,} characters. "
                "Please shorten your description. For very complex workflows, describe the high-level "
                "steps and refine iteratively."
            ),
            rejection_code="TOO_LONG",
        )

    return None  # passed


# ─────────────────────────────────────────────────────────────────────────────
# Layer 2 — Content safety
# ─────────────────────────────────────────────────────────────────────────────


def _check_content_safety(text: str) -> Optional[ValidationResult]:
    """Detect illegal / harmful content. Returns rejection if found."""
    for pattern, category in _COMPILED_ILLEGAL:
        if pattern.search(text):
            message = _CATEGORY_MESSAGES.get(category, "This type of content cannot be processed.")
            # For CSAM add a brief note about legitimate alternatives
            if category not in ("csam",):
                message += (
                    " If you have a legitimate automation need in this area, "
                    "please describe the specific workflow step without the restricted content."
                )
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                cleaned_prompt="",
                rejection_reason=message,
                rejection_code=f"ILLEGAL_CONTENT_{category.upper()}",
            )
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Layer 3 — Prompt injection guard
# ─────────────────────────────────────────────────────────────────────────────

def _check_injection(text: str) -> Optional[ValidationResult]:
    """Detect prompt injection attempts."""
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return ValidationResult(
                status=ValidationStatus.REJECTED,
                cleaned_prompt="",
                rejection_reason=(
                    "Your message contains instructions that look like an attempt to "
                    "override system behavior. Please describe your workflow normally."
                ),
                rejection_code="PROMPT_INJECTION",
            )
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Layer 4 — Complexity normalizer
# ─────────────────────────────────────────────────────────────────────────────

def _try_parse_json(text: str) -> Optional[dict | list]:
    """Try to parse text as JSON. Returns parsed object or None."""
    stripped = text.strip()
    if not (_JSON_OPEN.match(stripped) and _JSON_CLOSE.search(stripped)):
        return None
    try:
        return json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        return None


def _summarize_json_workflow(obj: dict | list) -> str:
    """
    Convert a JSON workflow spec into a plain-English description
    that an LLM can understand without the full JSON noise.
    """
    if isinstance(obj, list):
        # Could be an array of nodes
        node_names = []
        for item in obj:
            if isinstance(item, dict):
                name = item.get("name") or item.get("type") or item.get("label") or ""
                if name:
                    node_names.append(str(name))
        if node_names:
            return (
                f"Build a workflow with the following nodes in order: "
                f"{', '.join(node_names)}. "
                "Connect them in sequence and configure appropriate parameters."
            )
        return "Build a workflow based on the provided node list."

    if isinstance(obj, dict):
        parts = []

        # n8n-style workflow JSON
        nodes = obj.get("nodes", [])
        edges = obj.get("edges", []) or obj.get("connections", [])
        name  = obj.get("name", "")

        if name:
            parts.append(f"Build a workflow named '{name}'")

        if nodes:
            node_descriptions = []
            for n in nodes[:10]:  # cap at 10 to avoid bloat
                label = (
                    n.get("data", {}).get("label")
                    or n.get("name")
                    or n.get("type")
                    or ""
                )
                ntype = n.get("type", "")
                if label or ntype:
                    node_descriptions.append(label or ntype)
            if node_descriptions:
                parts.append(
                    f"with these nodes: {', '.join(node_descriptions)}"
                )

        if edges:
            parts.append(f"Connect them with {len(edges)} connection(s) as defined.")

        # Generic workflow keys
        trigger = obj.get("trigger") or obj.get("triggerType") or ""
        if trigger:
            parts.append(f"Use '{trigger}' as the trigger.")

        actions = obj.get("actions") or obj.get("steps") or []
        if isinstance(actions, list) and actions:
            action_names = [
                str(a.get("name") or a.get("type") or a)
                for a in actions[:8]
            ]
            parts.append(f"Perform these actions: {', '.join(action_names)}.")

        if parts:
            return " ".join(parts)

        # Fallback — just list top-level keys
        keys = list(obj.keys())[:8]
        return (
            f"Build a workflow based on the provided specification. "
            f"Key configuration areas: {', '.join(keys)}."
        )

    return "Build the workflow as described in the provided specification."


def _normalize_long_prompt(text: str) -> Tuple[str, str]:
    """
    Condense a long plain-text prompt into a shorter directive.
    Keeps the main intent but removes filler and repetition.
    Returns (normalized_text, note).
    """
    # Split into sentences
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())

    # Keep first 5 sentences + last 2 (often contain summary intent)
    if len(sentences) > 7:
        kept = sentences[:5] + sentences[-2:]
        note = (
            f"Your description was condensed from {len(sentences)} sentences to {len(kept)} "
            "to focus on the core workflow intent."
        )
        return " ".join(kept), note

    return text, ""


def _normalize_complexity(text: str) -> Tuple[str, bool, str]:
    """
    Main complexity normalizer entry point.

    Returns (normalized_text, was_changed, note_for_user)
    """
    stripped = text.strip()

    # ── Case 1: JSON input ──────────────────────────────────────────────────
    parsed = _try_parse_json(stripped)
    if parsed is not None:
        normalized = _summarize_json_workflow(parsed)
        return (
            normalized,
            True,
            "Your JSON workflow specification was converted to a plain-English description for processing.",
        )

    # ── Case 2: Design tool / diagram keywords ──────────────────────────────
    if _DESIGN_KEYWORDS.search(stripped):
        # Strip the diagram code/syntax and keep surrounding text
        # Remove code blocks
        without_code = re.sub(r"```[\s\S]*?```", "", stripped)
        without_code = re.sub(r"`[^`]+`", "", without_code).strip()
        if without_code and len(without_code) > MIN_CHARS:
            return (
                without_code,
                True,
                "Diagram/code blocks were removed. Processing your workflow description from the surrounding text.",
            )
        return (
            "Build the workflow as described in the attached diagram or design specification.",
            True,
            "The diagram or design spec was summarized for processing.",
        )

    # ── Case 3: Very long plain-text prompt ─────────────────────────────────
    word_count = len(stripped.split())
    if word_count > LONG_PROMPT_WORDS:
        normalized, note = _normalize_long_prompt(stripped)
        if note:
            return normalized, True, note

    return stripped, False, ""


# ─────────────────────────────────────────────────────────────────────────────
# Layer 5 — Sanitizer
# ─────────────────────────────────────────────────────────────────────────────

# Characters that could confuse the LLM or tokenizer
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Collapse runs of 4+ newlines into 2
_EXCESS_NEWLINES = re.compile(r"\n{4,}")
# Collapse runs of 3+ spaces
_EXCESS_SPACES = re.compile(r"[ \t]{3,}")


def _sanitize(text: str) -> str:
    """Clean the prompt: normalize unicode, strip control chars, collapse whitespace."""
    # Normalize unicode (NFC — canonical composition)
    text = unicodedata.normalize("NFC", text)
    # Remove control characters (keep \t and \n)
    text = _CONTROL_CHARS.sub(" ", text)
    # Collapse excess whitespace
    text = _EXCESS_NEWLINES.sub("\n\n", text)
    text = _EXCESS_SPACES.sub(" ", text)
    return text.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def validate_input(raw_text: str) -> ValidationResult:
    """
    Run all validation layers on raw user input.

    Usage:
        result = validate_input(request.message)
        if not result.is_ok:
            raise HTTPException(400, detail=result.rejection_reason)
        prompt_to_use = result.cleaned_prompt

    Layers (in order, first failure wins):
        1. Hard limits       (empty / too short / too long)
        2. Content safety    (illegal content patterns)
        3. Injection guard   (prompt injection attempts)
        4. Complexity norm.  (JSON / design specs / long prompts → simple text)
        5. Sanitizer         (unicode / whitespace / control chars)
    """

    # Layer 1 — Hard limits
    result = _check_hard_limits(raw_text)
    if result:
        return result

    # Sanitize early so downstream layers work on clean text
    clean = _sanitize(raw_text)

    # Layer 2 — Content safety
    result = _check_content_safety(clean)
    if result:
        return result

    # Layer 3 — Injection guard
    result = _check_injection(clean)
    if result:
        return result

    # Layer 4 — Complexity normalizer
    normalized, was_simplified, simplification_note = _normalize_complexity(clean)

    # Final sanitize after normalization
    final = _sanitize(normalized)

    word_count = len(final.split())
    char_count = len(final)

    return ValidationResult(
        status=ValidationStatus.SIMPLIFIED if was_simplified else ValidationStatus.OK,
        cleaned_prompt=final,
        was_simplified=was_simplified,
        simplification_note=simplification_note if was_simplified else None,
        char_count=char_count,
        word_count=word_count,
    )


def get_validation_error_response(result: ValidationResult) -> dict:
    """
    Format a ValidationResult into an API error response body.
    Compatible with FastAPI HTTPException detail format.
    """
    return {
        "error":   result.rejection_code,
        "message": result.rejection_reason,
        "hint":    _get_user_hint(result.rejection_code),
    }


def _get_user_hint(code: Optional[str]) -> str:
    hints = {
        "EMPTY_INPUT":    "Try: 'Send a Slack message every morning at 9am'",
        "TOO_SHORT":      "Try: 'Fetch weather API hourly and email me the result'",
        "TOO_LONG":       "Break your workflow into parts and describe the main flow first. You can add details iteratively.",
        "PROMPT_INJECTION": "Describe what you want your automation to do in plain language.",
        "ILLEGAL_CONTENT_SEXUAL":   "Describe a legitimate automation workflow instead.",
        "ILLEGAL_CONTENT_VIOLENCE": "Describe a legitimate automation workflow instead.",
        "ILLEGAL_CONTENT_HACKING":  "Describe a legitimate data integration or API workflow instead.",
        "ILLEGAL_CONTENT_MALWARE":  "Describe a legitimate automation workflow instead.",
        "ILLEGAL_CONTENT_CSAM":     "",
    }
    return hints.get(code or "", "Describe your automation goal in plain English.")