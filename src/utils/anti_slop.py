"""
Content Engine V1 — Anti-Slop Linter

Deterministic checks for cliché buzzwords, formulaic tropes,
excessive emojis, hashtag stuffing, "broetry" cadence, missing anchors,
and platform character limits.
"""

import re

# ── Cliché AI buzzwords (case-insensitive) ──────────────────────────────────
AI_BUZZWORDS = [
    "in today's fast-paced",
    "delve into",
    "game-changer",
    "let's dive in",
    "unlock the power",
    "tapestry",
    "revolutionize",
    "here's why it matters",
    "buckle up",
    "unleash",
]

# Regex for formulaic contrast tropes
CONTRAST_TROPES = re.compile(
    r"it's not (just )?.+[,.—-]+ it's .+" r"|" r"not just .+, but .+",
    re.IGNORECASE,
)

# Emoji pattern (match emoji characters)
EMOJI_PATTERN = re.compile(
    "["
    "\U0001f600-\U0001f64f"  # emoticons
    "\U0001f300-\U0001f5ff"  # symbols & pictographs
    "\U0001f680-\U0001f6ff"  # transport & map symbols
    "\U0001f1e0-\U0001f1ff"  # flags (iOS)
    "\U00002500-\U00002bef"  # geometric shapes
    "\U00002700-\U000027bf"  # dingbats
    "\U0000fe0f"  # variation selector-16
    "\U00002640-\U00002644"  # gender symbols
    "\u00ae"  # registered sign
    "\u00a9"  # copyright sign
    "]+",
    re.UNICODE,
)


def _count_emojis(text: str) -> int:
    """Return the number of emoji characters in text."""
    return len(EMOJI_PATTERN.findall(text))


def _count_hashtags(text: str) -> int:
    """Return the number of hashtags in text."""
    return len(re.findall(r"#\w+", text))


def _check_broetry(text: str) -> bool:
    """
    Check if >60% of lines are single short sentences (<60 chars)
    separated by blank lines.
    Returns True if broetry detected.
    """
    lines = text.split("\n")
    if not lines:
        return False

    # Strip trailing/leading whitespace from each line
    stripped = [l.strip() for l in lines]

    # Count lines that are single short sentences (<60 chars)
    short_sentence_count = 0
    non_empty_lines = [s for s in stripped if s]

    if not non_empty_lines:
        return False

    for line in non_empty_lines:
        # A "single short sentence" is a line that ends with . ! or ?
        # and is under 60 chars. We'll be lenient: just check length.
        if len(line) < 60 and len(line.split()) < 15:
            short_sentence_count += 1

    # >60% of non-empty lines are short sentences
    ratio = short_sentence_count / len(non_empty_lines)
    return ratio > 0.6


def check_anti_slop(text: str, platform: str) -> list[str]:
    """
    Run deterministic anti-slop checks on draft text.

    Args:
        text: The draft text to check.
        platform: Target platform ("linkedin" or "x").

    Returns:
        List of violation messages. Empty list = clean.
    """
    violations: list[str] = []

    # ── 1. Cliché AI buzzwords (case-insensitive) ────────────────────────
    text_lower = text.lower()
    for buzzword in AI_BUZZWORDS:
        if buzzword.lower() in text_lower:
            violations.append(f"Cliché AI buzzword detected: '{buzzword}'")

    # ── 2. Formulaic contrast tropes ──────────────────────────────────────
    if CONTRAST_TROPES.search(text):
        violations.append(
            "Formulaic contrast trope detected: 'it's not just X, but Y' pattern"
        )

    # ── 3. Excessive emojis ──────────────────────────────────────────────
    emoji_count = _count_emojis(text)
    if platform == "linkedin" and emoji_count > 2:
        violations.append(f"Too many emojis on LinkedIn: {emoji_count} (max 2 allowed)")
    elif platform == "x" and emoji_count > 1:
        violations.append(f"Too many emojis on X: {emoji_count} (max 1 allowed)")

    # ── 4. Hashtag stuffing ───────────────────────────────────────────────
    hashtag_count = _count_hashtags(text)
    if platform == "linkedin" and hashtag_count > 3:
        violations.append(
            f"Hashtag stuffing on LinkedIn: {hashtag_count} (max 3 allowed)"
        )
    elif platform == "x" and hashtag_count > 2:
        violations.append(f"Hashtag stuffing on X: {hashtag_count} (max 2 allowed)")

    # ── 5. "Broetry" cadence ───────────────────────────────────────────────
    if _check_broetry(text):
        violations.append(
            "Broetry cadence detected: >60% of lines are single short sentences <60 chars"
        )

    # ── 6. Missing concrete anchor (must have at least one specific number/metric,
    # tool/library name, or URL) ────────────────────────────────────────────
    has_number = bool(re.search(r"\b\d+%?\b", text))
    has_tool_library = bool(
        re.search(
            r"\b(PyTorch|TensorFlow|Keras|scikit-learn|LangGraph|AutoGen|CrewAI|AutoGPT|GPT-?[34]?|Llama|Qwen|NVIDIA|Groq|OpenAI|Anthropic|Gemini)\b",
            text,
            re.IGNORECASE,
        )
    )
    has_url = bool(re.search(r"https?://\S+", text))

    if not (has_number or has_tool_library or has_url):
        violations.append(
            "Missing concrete anchor: no specific number/metric, tool/library name, or URL found"
        )

    # ── 7. Platform character limits ────────────────────────────────────────
    char_limit = 280 if platform == "x" else 3000
    if len(text) > char_limit:
        violations.append(
            f"Text exceeds {char_limit} char limit for {platform}: {len(text)} chars"
        )

    return violations
