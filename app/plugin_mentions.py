"""Match a registered plugin name in the current user message."""
import re


def named(question, name, marker):
    # Latin identifiers can border Chinese prose. Dots and hyphens inside a
    # longer identifier are significant; final sentence punctuation is not.
    word = r"[a-zA-Z0-9_]" if name.isascii() else r"\w"
    before = rf"(?<!{word})(?<![@$./-])"
    after = rf"(?!{word}|[@/-]|\.{word})"
    marked = rf"(?<![a-zA-Z0-9_@$]){re.escape(marker)}"
    return re.search(rf"(?:{marked}|{before}){re.escape(name)}{after}", question, re.IGNORECASE) is not None
