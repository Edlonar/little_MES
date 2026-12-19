import json
from pathlib import Path

from openmes.core.i18n import CORE_LOCALES_DIR, Translator, parse_accept_language


def make(tmp_path: Path, files: dict[str, dict[str, object]]) -> Translator:
    for lang, data in files.items():
        (tmp_path / f"{lang}.json").write_text(json.dumps(data), encoding="utf-8")
    return Translator([tmp_path])


def test_core_catalogs_are_complete() -> None:
    translator = Translator([CORE_LOCALES_DIR])
    assert {"en", "fr"} <= set(translator.languages)
    for lang, report in translator.check().items():
        assert report == {"missing": [], "extra": []}, lang


def test_translate_with_params_and_fallback(tmp_path: Path) -> None:
    t = make(
        tmp_path,
        {
            "en": {"wo": {"start": "Start {operation}", "only_en": "English only"}},
            "fr": {"wo": {"start": "Démarrer {operation}"}},
        },
    )
    assert t.translate("fr", "wo.start", operation="OP10") == "Démarrer OP10"
    assert t.translate("fr", "wo.only_en") == "English only"
    assert t.translate("fr", "does.not.exist") == "does.not.exist"
    # A missing parameter is left visible instead of raising.
    assert t.translate("en", "wo.start") == "Start {operation}"


def test_plurals_follow_language_rules(tmp_path: Path) -> None:
    t = make(
        tmp_path,
        {
            "en": {"scrap": {"one": "{n} scrap", "other": "{n} scraps"}},
            "fr": {"scrap": {"one": "{n} rebut", "other": "{n} rebuts"}},
        },
    )
    assert t.translate("en", "scrap", n=1) == "1 scrap"
    assert t.translate("en", "scrap", n=0) == "0 scraps"
    assert t.translate("fr", "scrap", n=0) == "0 rebut"  # French: 0 is singular
    assert t.translate("fr", "scrap", n=2) == "2 rebuts"


def test_dropping_a_file_adds_a_language(tmp_path: Path) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    (extra / "de.json").write_text(json.dumps({"nav": {"logout": "Abmelden"}}), encoding="utf-8")
    t = Translator([CORE_LOCALES_DIR, extra])
    assert "de" in t.languages
    assert t.translate("de", "nav.logout") == "Abmelden"
    assert t.translate("de", "nav.users") == "Users"  # falls back to English
    assert "nav.users" in t.check()["de"]["missing"]


def test_extra_folder_overrides_core_keys(tmp_path: Path) -> None:
    (tmp_path / "fr.json").write_text(
        json.dumps({"nav": {"materials": "Références"}}), encoding="utf-8"
    )
    t = Translator([CORE_LOCALES_DIR, tmp_path])
    assert t.translate("fr", "nav.materials") == "Références"
    assert t.translate("fr", "nav.users") == "Utilisateurs"


def test_invalid_files_are_ignored(tmp_path: Path) -> None:
    (tmp_path / "en.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "Bad Name.json").write_text("{}", encoding="utf-8")
    t = Translator([tmp_path])
    assert t.languages == []
    assert t.translate("en", "a.b") == "a.b"


def test_language_negotiation(tmp_path: Path) -> None:
    t = make(tmp_path, {"en": {}, "fr": {}, "de": {}})
    # Profile wins over browser and site default.
    assert t.negotiate("de", accept_language="fr-FR,fr;q=0.9", default="en") == "de"
    # Browser language, with region stripped.
    assert t.negotiate(None, accept_language="fr-CA,en;q=0.5", default="de") == "fr"
    # Unsupported browser languages fall through to the site default.
    assert t.negotiate(None, accept_language="ja,zh;q=0.8", default="de") == "de"
    assert t.negotiate(None, accept_language=None, default=None) == "en"


def test_parse_accept_language_orders_by_quality() -> None:
    assert parse_accept_language("en;q=0.5, fr-FR, de;q=0.8, *;q=0.1") == ["fr-FR", "de", "en"]
    assert parse_accept_language("") == []
