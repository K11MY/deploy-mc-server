"""Catppuccin colours (https://catppuccin.com/palette) for the dashboard, status and health."""
import os

THEMES = {
    'mocha': {'base': '1e1e2e', 'text': 'cdd6f4', 'grey': '9399b2', 'faint': '45475a', 'red': 'f38ba8', 'peach': 'fab387', 'yellow': 'f9e2af',
              'green': 'a6e3a1', 'teal': '94e2d5', 'blue': '89b4fa', 'mauve': 'cba6f7', 'lavender': 'b4befe'},
    'frappe': {'base': '303446', 'text': 'c6d0f5', 'grey': '949cbb', 'faint': '51576d', 'red': 'e78284', 'peach': 'ef9f76', 'yellow': 'e5c890',
               'green': 'a6d189', 'teal': '81c8be', 'blue': '8caaee', 'mauve': 'ca9ee6', 'lavender': 'babbf1'},
}
# For terminals with only 8 colours
BASIC = {'base': 0, 'text': 7, 'grey': 7, 'faint': 7, 'red': 1, 'peach': 3, 'yellow': 3, 'green': 2, 'teal': 6, 'blue': 4, 'mauve': 5, 'lavender': 4}
STEPS = (0, 95, 135, 175, 215, 255)


def rgb(theme, name):
    h = THEMES[theme][name]
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def nearest(theme):
    """Map each colour to a different, closest entry of the standard 256-colour palette."""
    standard = {16 + 36 * r + 6 * g + b: (STEPS[r], STEPS[g], STEPS[b]) for r in range(6) for g in range(6) for b in range(6)}
    standard.update({232 + i: (8 + 10 * i,) * 3 for i in range(24)})
    out = {}
    for name in THEMES[theme]:
        want = rgb(theme, name)
        out[name] = min((n for n in standard if n not in out.values()), key=lambda n: sum((a - b) ** 2 for a, b in zip(standard[n], want, strict=False)))
    return out


def ansi(theme, name, bold=False):
    """The escape code that starts this text colour."""
    if os.environ.get('COLORTERM') in ('truecolor', '24bit'):
        code = '38;2;%d;%d;%d' % rgb(theme, name)
    elif '256color' in os.environ.get('TERM', ''):
        code = f'38;5;{nearest(theme)[name]}'
    else:
        code = str(30 + BASIC[name])
    return f'\033[{"1;" if bold else ""}{code}m'
