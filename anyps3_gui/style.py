"""Application style derived from the desktop's palette and font, light or dark."""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication


def mix(first, second, amount):
    """amount=0 gives first, 1 gives second."""
    return QColor(*(round(a+(b-a)*amount) for a, b in zip(first.getRgb()[:3], second.getRgb()[:3]))).name()


def stylesheet(palette, font):
    window, base, text = palette.window().color(), palette.base().color(), palette.windowText().color()
    accent, on_accent = palette.highlight().color(), palette.highlightedText().color()
    dark = window.lightness() < 128
    border = mix(window, text, .22)
    size = font.pointSizeF() if font.pointSizeF() > 0 else 10
    # Message colours: a tint of the window colour with a readable strong tone.
    tones = {"error": "#ff8a75" if dark else "#a32a12", "warning": "#f0b95a" if dark else "#7a4d00",
             "success": "#7fd08a" if dark else "#1b6b2a", "info": mix(accent, QColor("white"), .6) if dark else mix(accent, QColor("black"), .35)}
    rules = [f"""
        QLabel#heading {{ font-size: {size*1.45:.1f}pt; font-weight: 600; }}
        QLabel#title {{ font-size: {size*1.6:.1f}pt; font-weight: 600; }}
        QLabel#state {{ font-size: {size*1.2:.1f}pt; font-weight: 600; }}
        QLabel#section {{ font-size: {size*1.1:.1f}pt; font-weight: 600; padding-top: 10px; }}
        QLabel#muted {{ color: {mix(window, text, .68)}; }}
        QFrame#card {{ background: {base.name()}; border: 1px solid {border}; border-radius: 6px; }}
        QPushButton, QToolButton#menu {{ padding: 6px 12px; }}
        QToolButton#menu::menu-indicator {{ image: none; }}
        QPushButton#primary {{ background: {accent.name()}; color: {on_accent.name()}; border: 1px solid {mix(accent, text, .25)};
            border-radius: 4px; padding: 8px 22px; font-weight: 600; }}
        QPushButton#primary:hover {{ background: {mix(accent, on_accent, .12)}; }}
        QPushButton#primary:pressed {{ background: {mix(accent, text, .2)}; }}
        QPushButton#primary:focus {{ border: 2px solid {text.name()}; padding: 7px 21px; }}
        QPushButton#primary:disabled {{ background: {mix(window, text, .12)}; color: {mix(window, text, .5)}; border-color: {border}; }}
        QListWidget::item {{ padding: 8px 6px; }}
    """]
    for tone, colour in tones.items():
        rules.append(f"""
        QLabel[tone="{tone}"] {{ color: {colour}; }}
        QFrame#banner[tone="{tone}"] {{ background: {mix(window, QColor(colour), .12)}; border: 1px solid {colour}; border-radius: 6px; }}
        QFrame#banner[tone="{tone}"] QLabel {{ background: transparent; }}
        """)
    return "".join(rules)


def set_tone(widget, tone):
    """Colour a label or frame as error, warning, success, info or (None) plain."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def apply_style(app):
    app.setStyle("Fusion")

    def refresh(*_):
        app.setStyleSheet(stylesheet(QApplication.palette(), app.font()))

    refresh()
    # The desktop may switch between light and dark while the window is open.
    app.styleHints().colorSchemeChanged.connect(refresh)
