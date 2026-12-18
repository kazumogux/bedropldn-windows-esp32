"""Localized log lines that can re-render in another language."""

from __future__ import annotations


class LocalizedLog(str):
    """A log line carrying its message table, key and arguments.

    Behaves as the rendered string in the language it was created
    with, so existing log consumers are unchanged. The GUI keeps
    these in its history and re-renders them when the UI language
    switches.
    """

    def __new__(cls, text, table, key, kwargs):
        obj = super().__new__(cls, text)
        obj._table = table
        obj._key = key
        obj._kwargs = dict(kwargs)
        return obj

    def render(self, lang: str) -> str:
        table = self._table.get(lang) or self._table.get("en") or {}
        template = table.get(self._key)
        if template is None:
            return str(self)
        try:
            return template.format(**self._kwargs)
        except Exception:
            return str(self)


def localized(table, lang, key, **kwargs) -> LocalizedLog:
    code = lang if lang in table else "en"
    text = table[code][key].format(**kwargs)
    return LocalizedLog(text, table, key, kwargs)
