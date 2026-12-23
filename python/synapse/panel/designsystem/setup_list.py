"""How the list of Solaris setups is painted. Set on the list itself, over the panel's sheet."""
from __future__ import annotations

from pathlib import Path

from . import tokens as t


def stylesheet(scale: float = t.FONT_SCALE_DEFAULT) -> str:
    s = lambda px: t.scaled(px, scale)
    root = "QWidget#DsSetupList"
    arrow = (Path(__file__).parent / "icons" / "chevron-down.svg").as_posix()
    return f"""
{root}, {root} QScrollArea, QWidget#DsSetupPage {{ background: {t.PANEL}; border: none; }}
{root} QComboBox, {root} QLineEdit {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; border-radius: {t.RADIUS_SM}px;
    padding: {s(t.SPACE_XS)}px {s(t.SPACE_SM)}px;
    min-height: {s(t.SPACE_MD + t.SPACE_XS)}px; font-size: {s(t.SIZE_BODY)}px;
}}
{root} QComboBox::drop-down {{ border: none; width: {s(t.SPACE_LG)}px; }}
{root} QComboBox::down-arrow {{ image: url("{arrow}"); width: {s(t.SPACE_12)}px; height: {s(t.SPACE_12)}px; }}
{root} QComboBox QLineEdit {{ border: none; padding: 0; min-height: 0; }}
{root} QComboBox:focus, {root} QLineEdit:focus {{ border-color: {t.CONTROL_OUTLINE}; }}
{root} QComboBox QLineEdit:focus {{ border: none; }}
{root} QComboBox QAbstractItemView {{
    background: {t.FIELD_INSET}; color: {t.TEXT_PRIMARY};
    border: 1px solid {t.BORDER}; selection-background-color: {t.HOVER_BG};
    selection-color: {t.TEXT_PRIMARY};
}}
{root} QPushButton#DsButton[variant="primary"] {{ background: {t.WARM}; color: {t.TEXT_ON_ACCENT}; }}
{root} QPushButton#DsButton[variant="primary"]:hover {{ background: {t.WARM_HOVER}; }}
{root} QPushButton#DsButton[variant="primary"]:pressed {{ background: {t.WARM_PRESS}; }}
{root} QPushButton#DsButton[variant="primary"]:disabled {{ background: {t.DISABLED_BG}; color: {t.TEXT_DISABLED}; }}
"""


def apply(widget, scale: float = t.FONT_SCALE_DEFAULT) -> None:
    widget.setStyleSheet(stylesheet(scale))
