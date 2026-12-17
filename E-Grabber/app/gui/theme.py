"""
Accent (highlight) color for the whole app.

Call apply_accent(name) BEFORE creating widgets so CustomTkinter picks the colors
up from its theme; widgets that hard-code the accent use accent() / accent_hover().
Semantic colors (green = start/done, red = delete/error, orange = pause) stay fixed.
"""
import customtkinter as ctk

ACCENTS = {
    "Blue":   ("#1f6aa5", "#144870"),
    "Red":    ("#c0392b", "#922b21"),
    "Green":  ("#2e8b57", "#1e6b42"),
    "Cyan":   ("#0e9aa7", "#0a7480"),
    "Brown":  ("#8b5a2b", "#6b4420"),
    "Orange": ("#d35400", "#a04000"),
    "Purple": ("#7d3c98", "#5b2c6f"),
    "Pink":   ("#c2185b", "#8e1244"),
    "Teal":   ("#00897b", "#00695c"),
    "Gray":   ("#5d6d7e", "#46535f"),
}

_current = "Blue"

# (widget, theme key) -> use "fg" or "hover" shade
_THEME_KEYS = {
    "CTkButton": {"fg_color": "fg", "hover_color": "hover"},
    "CTkCheckBox": {"fg_color": "fg", "hover_color": "hover"},
    "CTkRadioButton": {"fg_color": "fg", "hover_color": "hover"},
    "CTkSwitch": {"progress_color": "fg"},
    "CTkProgressBar": {"progress_color": "fg"},
    "CTkSlider": {"button_color": "fg", "button_hover_color": "hover", "progress_color": "fg"},
    "CTkOptionMenu": {"fg_color": "fg", "button_color": "hover", "button_hover_color": "hover"},
    "CTkComboBox": {"button_color": "fg", "button_hover_color": "hover"},
    "CTkSegmentedButton": {"selected_color": "fg", "selected_hover_color": "hover"},
}


def accent() -> str:
    return ACCENTS.get(_current, ACCENTS["Blue"])[0]


def accent_hover() -> str:
    return ACCENTS.get(_current, ACCENTS["Blue"])[1]


def apply_accent(name: str):
    """Set the accent color in CustomTkinter's theme (affects widgets created afterwards)."""
    global _current
    _current = name if name in ACCENTS else "Blue"
    fg, hover = ACCENTS[_current]
    theme = ctk.ThemeManager.theme
    for widget, keys in _THEME_KEYS.items():
        section = theme.get(widget)
        if not isinstance(section, dict):
            continue
        for key, shade in keys.items():
            if key in section:
                color = fg if shade == "fg" else hover
                section[key] = [color, color]
