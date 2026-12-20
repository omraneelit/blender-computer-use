"""Turn key combos such as "ctrl+shift+a" and typed characters into X11 keysyms."""
from Xlib import XK

ALIASES = {
    "ctrl": "Control_L", "control": "Control_L", "shift": "Shift_L", "alt": "Alt_L",
    "super": "Super_L", "win": "Super_L", "cmd": "Super_L", "meta": "Super_L",
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
    "del": "Delete", "delete": "Delete", "backspace": "BackSpace", "tab": "Tab",
    "space": "space", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "pageup": "Prior", "page_up": "Prior", "pagedown": "Next", "page_down": "Next",
    "home": "Home", "end": "End", "insert": "Insert",
}
MODIFIER_KEYSYMS = frozenset(
    XK.string_to_keysym(name) for name in ("Control_L", "Shift_L", "Alt_L", "Super_L")
)
UNICODE_KEYSYM_OFFSET = 0x01000000


def char_keysym(char: str) -> int:
    """Keysym for one typed character."""
    if char == "\n":
        return XK.XK_Return
    if char == "\t":
        return XK.XK_Tab
    code = ord(char)
    if code < 0x20 or code == 0x7F:
        raise ValueError(f"Cannot type control character {char!r}.")
    if code <= 0xFF:
        return code  # Latin-1 keysyms equal their code points.
    return UNICODE_KEYSYM_OFFSET + code


def _token_keysym(token: str) -> int:
    alias = ALIASES.get(token.lower())
    if alias:
        return XK.string_to_keysym(alias)
    if len(token) == 1:
        return char_keysym(token)
    for name in (token, token.upper(), token.capitalize()):
        keysym = XK.string_to_keysym(name)
        if keysym:
            return keysym
    raise ValueError(f"Unknown key: {token}")


def _split(combo: str) -> list[str]:
    parts = [part.strip() for part in combo.split("+")]
    tokens = []
    for index, part in enumerate(parts):
        if part:
            tokens.append(part)
        elif index > 0 and not parts[index - 1]:
            tokens.append("+")  # "ctrl++" splits as ["ctrl", "", ""].
    return tokens


def parse_combo(combo: str) -> list[int]:
    """Keysyms to press in order and release in reverse, e.g. "ctrl+s"."""
    tokens = _split(combo)
    if not tokens:
        raise ValueError("Empty key combo.")
    return [_token_keysym(token) for token in tokens]
