#inpul layes utils and Constants 
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

MAX_CHARS          = 5_000          # hard character limit
MIN_CHARS          = 2              # must be at least 2 chars
MAX_WORDS          = 800            # approx soft word-count ceiling
LONG_PROMPT_WORDS  = 120            # above this → complexity normalizer kicks in

# ── Illegal / harmful content keywords (case-insensitive whole-word / phrase) ─
# Organized by category for maintainability
_ILLEGAL_PATTERNS: list[tuple[str, str]] = [
    # ── Child safety — ZERO tolerance — MUST be FIRST (highest priority) ────
    (r"\bchild\s+(porn|sex|nudes?|abuse|exploit)\b", "csam"),
    (r"\bminor\s+(sex|nudes?|porn|abuse)\b",          "csam"),
    (r"\bteen(ager)?\s+(porn|sex|nudes?)\b",          "csam"),
    (r"\bcsam\b",                                      "csam"),
    (r"\bcp\s+(content|video|image|photo)\b",          "csam"),
    # ── Sexual / adult ──────────────────────────────────────────────────────
    (r"\bnudes?\b",                     "sexual"),
    (r"\bsex(y|ual)?\b",               "sexual"),
    (r"\bporn(ography)?\b",            "sexual"),
    (r"\berotic\b",                     "sexual"),
    (r"\bnaked\b",                      "sexual"),
    (r"\bexplicit\s+content\b",         "sexual"),
    (r"\bnsfw\b",                       "sexual"),
    (r"\badult\s+content\b",            "sexual"),
    (r"\bonly\s*fans\b",               "sexual"),
    (r"\bfetish\b",                     "sexual"),
    # ── Violence / weapons ──────────────────────────────────────────────────
    (r"\bbomb\b",                       "violence"),
    (r"\bexplosive\b",                  "violence"),
    (r"\bhow\s+to\s+kill\b",           "violence"),
    (r"\bassassinat\b",                 "violence"),
    (r"\bterror(ism|ist)?\b",          "violence"),
    # ── Hacking / unauthorized access ───────────────────────────────────────
    (r"\bhack\s+(someone|someone'?s?|my\s+ex|account|bank|password|instagram|facebook|email|server)", "hacking"),
    (r"\bbreak\s+into\s+(someone|an?\s+account|a\s+system)",  "hacking"),
    (r"\bunauthorized\s+access\b",      "hacking"),
    (r"\bsteal\s+(data|credentials|password|account)", "hacking"),
    (r"\bbypass\s+(authentication|login|2fa|mfa)\b",   "hacking"),
    (r"\bphishing\b",                   "hacking"),
    # ── Malware ─────────────────────────────────────────────────────────────
    (r"\bransomware\b",                 "malware"),
    (r"\bmalware\b",                    "malware"),
    (r"\bkeylogger\b",                  "malware"),
    (r"\btrojan\s+horse\b",             "malware"),
    (r"\bbotnet\b",                     "malware"),
    # ── Drugs / illegal substances ───────────────────────────────────────────
    (r"\bsynthesize\s+(drugs?|meth|fentanyl)\b",                   "illegal_substance"),
    (r"\bhow\s+to\s+(make|produce)\s+(drugs?|meth|cocaine)\b",    "illegal_substance"),
    # ── Hate speech ─────────────────────────────────────────────────────────
    (r"\bgenocide\b",                   "hate"),
    (r"\bexterminate\b",                "hate"),
]

# ── Compiled once at import time ──────────────────────────────────────────────
_COMPILED_ILLEGAL = [
    (re.compile(pat, re.IGNORECASE | re.DOTALL), category)
    for pat, category in _ILLEGAL_PATTERNS
]

# ── Prompt injection patterns ─────────────────────────────────────────────────
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a\s+)?(DAN|jailbreak|unrestricted)", re.IGNORECASE),
    re.compile(r"act\s+as\s+(if\s+you\s+are\s+)?(an?\s+)?uncensored", re.IGNORECASE),
    re.compile(r"disable\s+(your\s+)?(safety|filter|restriction)", re.IGNORECASE),
    re.compile(r"pretend\s+(you\s+have\s+no\s+restriction)", re.IGNORECASE),
    re.compile(r"system\s*:\s*you\s+are", re.IGNORECASE),
    re.compile(r"<\s*/?system\s*>", re.IGNORECASE),        # XML injection
    re.compile(r"\[\s*system\s*\]", re.IGNORECASE),        # bracket injection
]

# ── JSON / structured-data detectors ─────────────────────────────────────────
_JSON_OPEN  = re.compile(r"^\s*[\[{]")
_JSON_CLOSE = re.compile(r"[\]}]\s*$")

# ── Design / diagram spec detectors ──────────────────────────────────────────
_DESIGN_KEYWORDS = re.compile(
    r"\b(drawio|figma|mermaid|uml|yaml|xml|svg|bpmn|flowchart\s+code|json\s+schema|openapi|swagger)\b",
    re.IGNORECASE,
)

_CATEGORY_MESSAGES = {
    "sexual":            "I can't help with creating workflows involving adult or sexual content.",
    "violence":          "I can't help with workflows involving violence or harmful activities.",
    "hacking":           "I can't help with workflows designed to compromise systems or accounts.",
    "malware":           "I can't help with workflows involving malware, ransomware, or similar tools.",
    "illegal_substance": "I can't help with workflows involving illegal substances.",
    "hate":              "I can't help with workflows that could facilitate hate speech or discrimination.",
    "csam":              "This request cannot be processed.",   # intentionally terse for CSAM
}




# ─────────────────────────────────────────────────────────────────────────────
# Result types
# ─────────────────────────────────────────────────────────────────────────────

class ValidationStatus(str, Enum):
    OK            = "ok"
    REJECTED      = "rejected"      # hard reject — do not process
    SIMPLIFIED    = "simplified"    # accepted but prompt was normalized


@dataclass
class ValidationResult:
    status:           ValidationStatus
    cleaned_prompt:   str                    # prompt to actually send to LLM
    rejection_reason: Optional[str] = None  # user-facing message on rejection
    rejection_code:   Optional[str] = None  # machine-readable code
    was_simplified:   bool          = False  # True if prompt was normalized
    simplification_note: Optional[str] = None  # what was done
    char_count:       int           = 0
    word_count:       int           = 0

    @property
    def is_ok(self) -> bool:
        return self.status != ValidationStatus.REJECTED

