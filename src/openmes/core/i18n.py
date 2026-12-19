"""Translations loaded from one JSON file per language (ADR-11, ENF-60 to ENF-64).

Files are read at start-up from the core ``locales`` folder, then from the folder
set in ``OPENMES_LOCALES_DIR``: dropping ``de.json`` there adds German without
touching the code. Keys are hierarchical and in English, e.g. ``work_order.start``.
Values may contain ``{name}`` parameters and plural forms (``one`` / ``other``,
plus any CLDR category such as ``few`` or ``many``) selected with the ``n`` parameter.
English is the reference and the fallback for any missing key.
"""

import json
import logging
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from babel import Locale, UnknownLocaleError
from babel.dates import format_datetime as babel_format_datetime
from babel.dates import get_timezone
from babel.numbers import format_decimal as babel_format_decimal

logger = logging.getLogger(__name__)

REFERENCE_LANGUAGE = "en"
CORE_LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
_LANG_RE = re.compile(r"^[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$")
_PLURAL_KEYS = {"zero", "one", "two", "few", "many", "other"}


def flatten(tree: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested keys to dotted keys. Plural dicts are kept as leaves."""
    out: dict[str, Any] = {}
    for key, value in tree.items():
        full = f"{prefix}{key}"
        if isinstance(value, dict) and not (value and set(value) <= _PLURAL_KEYS):
            out.update(flatten(value, f"{full}."))
        else:
            out[full] = value
    return out


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


class _SafeDict(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class Translator:
    def __init__(self, directories: Iterable[Path]) -> None:
        self.directories = [d for d in directories if d]
        self.catalogs: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        trees: dict[str, dict[str, Any]] = {}
        for directory in self.directories:
            if not directory.is_dir():
                logger.warning("locales directory not found: %s", directory)
                continue
            for path in sorted(directory.glob("*.json")):
                lang = path.stem
                if not _LANG_RE.match(lang):
                    logger.warning("ignoring translation file with invalid name: %s", path)
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    logger.error("cannot load translation file %s: %s", path, exc)
                    continue
                _deep_merge(trees.setdefault(lang, {}), data)
        self.catalogs = {lang: flatten(tree) for lang, tree in trees.items()}

    @property
    def languages(self) -> list[str]:
        return sorted(self.catalogs)

    def language_name(self, lang: str) -> str:
        try:
            name: str = Locale.parse(lang).get_display_name(lang) or lang
            return name[:1].upper() + name[1:]
        except (ValueError, UnknownLocaleError):
            return lang

    def supported(self, lang: str | None) -> str | None:
        """Return the loaded language matching ``lang`` (exact, then base), or None."""
        if not lang:
            return None
        lang = lang.replace("_", "-")
        if lang in self.catalogs:
            return lang
        base = lang.split("-")[0].lower()
        return base if base in self.catalogs else None

    def negotiate(
        self,
        *preferred: str | None,
        accept_language: str | None = None,
        default: str | None = None,
    ) -> str:
        """Profile / explicit choice, then browser languages, then site default, then English."""
        candidates = [*preferred, *parse_accept_language(accept_language), default]
        for candidate in candidates:
            found = self.supported(candidate)
            if found:
                return found
        return REFERENCE_LANGUAGE

    def _lookup(self, lang: str, key: str) -> Any:
        value = self.catalogs.get(lang, {}).get(key)
        if value is None and lang != REFERENCE_LANGUAGE:
            value = self.catalogs.get(REFERENCE_LANGUAGE, {}).get(key)
        return value

    def translate(self, lang: str, key: str, **params: Any) -> str:
        value = self._lookup(lang, key)
        if value is None:
            return key
        if isinstance(value, dict):
            n = params.get("n", 0)
            category = _plural_category(lang, n)
            value = value.get(category) or value.get("other") or next(iter(value.values()))
        text = str(value)
        if params:
            text = text.format_map(_SafeDict(params))
        return text

    def check(self) -> dict[str, dict[str, list[str]]]:
        """Missing and extra keys of each language compared with English."""
        reference = set(self.catalogs.get(REFERENCE_LANGUAGE, {}))
        report: dict[str, dict[str, list[str]]] = {}
        for lang, catalog in self.catalogs.items():
            if lang == REFERENCE_LANGUAGE:
                continue
            keys = set(catalog)
            report[lang] = {
                "missing": sorted(reference - keys),
                "extra": sorted(keys - reference),
            }
        return report


def _plural_category(lang: str, n: Any) -> str:
    try:
        category: str = Locale.parse(lang.replace("-", "_")).plural_form(abs(n))
        return category
    except (ValueError, TypeError, UnknownLocaleError):
        return "one" if n == 1 else "other"


def parse_accept_language(header: str | None) -> list[str]:
    if not header:
        return []
    items: list[tuple[float, str]] = []
    for part in header.split(","):
        piece = part.strip()
        if not piece:
            continue
        lang, _, params = piece.partition(";")
        quality = 1.0
        if params.strip().startswith("q="):
            try:
                quality = float(params.strip()[2:])
            except ValueError:
                quality = 0.0
        if lang != "*" and quality > 0:
            items.append((quality, lang.strip()))
    items.sort(key=lambda item: -item[0])
    return [lang for _, lang in items]


def format_datetime(value: datetime | None, lang: str, tz: str = "UTC") -> str:
    if value is None:
        return ""
    try:
        return str(
            babel_format_datetime(
                value, "short", tzinfo=get_timezone(tz), locale=lang.replace("-", "_")
            )
        )
    except (LookupError, ValueError, UnknownLocaleError):
        return value.isoformat()


def format_number(value: Any, lang: str) -> str:
    if value is None:
        return ""
    try:
        return str(babel_format_decimal(value, locale=lang.replace("-", "_")))
    except (ValueError, UnknownLocaleError):
        return str(value)
