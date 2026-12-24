"""Is a PIN written down in this text?"""
import re


def holds_pin(text: str, *pins: str) -> bool:
    """True for a PIN that stands by itself. Four digits also turn up by chance inside a longer
    number, a time such as 1700135790 for one, or inside a hash: that is no stored PIN."""
    return any(re.search(r"(?<![0-9a-f.])%s(?![0-9a-f])" % re.escape(pin), text) for pin in pins)
