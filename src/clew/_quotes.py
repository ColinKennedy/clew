"""Inline backtick spans shared by phrase capture and ranked name recognition."""

import re

# A longer delimiter lets a snippet contain shorter runs of backticks.
BACKTICKS = re.compile(
    r"(?<!`)(?P<fence>`{1,3})(?!`)(?P<content>[^\r\n]*?)(?<!`)(?P=fence)(?!`)"
)
