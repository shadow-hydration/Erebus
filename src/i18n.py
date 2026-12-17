"""Internationalisation: `t(key)` -> text in the active language (English default, Italian bundled).

Tables are JSON files in `locales/<code>.json` (flat `key -> text`; `{name}` placeholders). Legacy
`locale/en.lang` strings live in the same tables under the `lang.` prefix and are reached through `tl(key)`.

`t()` returns a `TStr` (a `str` that remembers its key). `install_widget_binding()` patches the Qt setters so
that any widget text / tooltip / placeholder / title set from a `TStr` is re-translated automatically by
`set_language()`; setting a plain `str` afterwards (live values, f-strings) drops the binding for that property.
Unknown language or key never raises: unknown language -> `en`, unknown key -> the English text, then the key."""
from __future__ import annotations

import json
import os
import sys
import weakref
from pathlib import Path

DEFAULT_LANGUAGE = "en"
LANGUAGES = {"en": "English", "it": "Italiano"}      # code -> native name (shown in Settings -> General)

_tables: dict[str, dict[str, str]] = {}
_current = DEFAULT_LANGUAGE
_listeners: list = []
_bound: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # widget -> {prop: TStr}
_orig: dict = {}                                                    # (class, name) -> unpatched setter
_installed = False


def locales_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parent.parent
    return root / "locales"


def normalize(code) -> str:
    c = str(code or "").strip().lower().replace("_", "-").split("-")[0]
    return c if c in LANGUAGES else DEFAULT_LANGUAGE


def load_table(code: str) -> dict[str, str]:
    code = normalize(code)
    if code not in _tables:
        try:
            data = json.loads((locales_dir() / f"{code}.json").read_text(encoding="utf-8"))
            _tables[code] = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _tables[code] = {}
    return _tables[code]


def reload() -> None:
    _tables.clear()


def get_language() -> str:
    return _current


def available() -> list[tuple[str, str]]:
    return list(LANGUAGES.items())


class TStr(str):
    """Translated text that remembers how to re-translate itself."""
    key: str
    kw: dict
    tf: str
    sfx: str

    def __new__(cls, text: str, key: str = "", kw: dict | None = None, tf: str = "", sfx: str = ""):
        o = super().__new__(cls, text)
        o.key, o.kw, o.tf, o.sfx = key, kw or {}, tf, sfx
        return o

    def upper(self):
        return TStr(str.upper(self), self.key, self.kw, "upper", self.sfx)

    def lower(self):
        return TStr(str.lower(self), self.key, self.kw, "lower", self.sfx)

    def __add__(self, other):
        """`t('x') + ' *'` keeps the key: the suffix is re-applied on every language switch."""
        if isinstance(other, str) and not isinstance(other, TStr) and self.key:
            return TStr(str.__add__(self, other), self.key, self.kw, self.tf, self.sfx + other)
        return str.__add__(self, other)


def _render(key: str, kw: dict, tf: str, code: str, sfx: str = "") -> str:
    text = load_table(code).get(key)
    if text is None:
        text = load_table(DEFAULT_LANGUAGE).get(key, key)
    if kw:
        try:
            text = text.format(**kw)
        except (KeyError, IndexError, ValueError):
            pass
    if tf == "upper":
        text = text.upper()
    elif tf == "lower":
        text = text.lower()
    return text + sfx


def t(key: str, **kw) -> TStr:
    return TStr(_render(key, kw, "", _current), key, kw)


def tl(key: str) -> TStr:
    """Legacy `.lang` key (`tl('settings')`): table entry `lang.<key>`; unknown keys come back unchanged."""
    full = "lang." + key
    if full in load_table(_current) or full in load_table(DEFAULT_LANGUAGE):
        return TStr(_render(full, {}, "", _current), full)
    return TStr(key, "", {})


def has_key(key: str, code: str | None = None) -> bool:
    return key in load_table(code or _current)


def on_change(fn) -> None:
    """Call `fn(code)` after every language switch. Bound methods are held weakly (pages come and go)."""
    ref = weakref.WeakMethod(fn) if hasattr(fn, "__self__") else (lambda f=fn: f)
    _listeners.append(ref)


def off_change(fn) -> None:
    _listeners[:] = [r for r in _listeners if r() is not None and r() != fn]


def set_language(code) -> str:
    """Activate a language (unknown -> en), re-translate every bound widget, notify listeners. Returns the code."""
    global _current
    new = normalize(code)
    changed = new != _current
    _current = new
    load_table(new); load_table(DEFAULT_LANGUAGE)
    if changed:
        retranslate()
        _listeners[:] = [r for r in _listeners if r() is not None]
        for ref in list(_listeners):
            fn = ref()
            if fn is None:
                continue
            try:
                fn(new)
            except Exception:                         # a broken listener must never abort a language switch
                pass
    return new


# ---- widget binding ----
_SETTERS = {"text": "setText", "tip": "setToolTip", "ph": "setPlaceholderText", "title": "setTitle", "wtitle": "setWindowTitle"}


def _bind(widget, prop: str, value) -> None:
    props = _bound.get(widget)
    if isinstance(value, TStr) and value.key:
        if props is None:
            props = _bound[widget] = {}
        props[prop] = value
    elif props is not None:
        props.pop(prop, None)


def retranslate() -> None:
    for widget, props in list(_bound.items()):
        for prop, ts in list(props.items()):
            setter = _orig.get((type(widget), _SETTERS[prop])) or _find_orig(widget, _SETTERS[prop])
            if setter is None:
                continue
            try:
                _call(setter, widget, _render(ts.key, ts.kw, ts.tf, _current, ts.sfx))
            except RuntimeError:                      # underlying C++ object already deleted
                props.pop(prop, None)


def _call(fn, obj, *a, **k):
    """sip method descriptors are not directly callable: bind them to the instance first."""
    get = getattr(fn, "__get__", None)
    return (get(obj, type(obj))(*a, **k)) if get is not None else fn(obj, *a, **k)


def _find_orig(widget, name):
    for cls in type(widget).__mro__:
        if (cls, name) in _orig:
            return _orig[(cls, name)]
    return None


def _patch_setter(cls, name: str, prop: str) -> None:
    if name not in cls.__dict__ or (cls, name) in _orig:
        return
    orig = cls.__dict__[name]
    _orig[(cls, name)] = orig

    def setter(self, value, *a, _o=orig, _p=prop):
        _call(_o, self, value, *a)
        _bind(self, _p, value)
    setter.__name__ = name
    setattr(cls, name, setter)


def _patch_init(cls, prop: str) -> None:
    if (cls, "__init__") in _orig:
        return
    orig = cls.__init__
    _orig[(cls, "__init__")] = orig

    def init(self, *a, _o=orig, _p=prop, **k):
        _call(_o, self, *a, **k)
        if a and isinstance(a[0], TStr):
            _bind(self, _p, a[0])
    setattr(cls, "__init__", init)


def install_widget_binding() -> None:
    """Idempotent: patch the Qt text setters / constructors that take user-visible strings."""
    global _installed
    if _installed:
        return
    from PyQt6.QtWidgets import (QAbstractButton, QCheckBox, QGroupBox, QLabel, QLineEdit, QPushButton, QRadioButton,
                                 QTextEdit, QPlainTextEdit, QWidget)
    _patch_setter(QLabel, "setText", "text")
    _patch_setter(QAbstractButton, "setText", "text")
    _patch_setter(QGroupBox, "setTitle", "title")
    _patch_setter(QWidget, "setToolTip", "tip")
    _patch_setter(QWidget, "setWindowTitle", "wtitle")
    for c in (QLineEdit, QTextEdit, QPlainTextEdit):
        _patch_setter(c, "setPlaceholderText", "ph")
    for c in (QLabel, QPushButton, QCheckBox, QRadioButton):
        _patch_init(c, "text")
    _patch_init(QGroupBox, "title")
    _installed = True
