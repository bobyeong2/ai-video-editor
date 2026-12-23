"""Check literal matching and JSON persistence."""

import json
from pathlib import Path

import pytest

from app.services import glossary
from app.services.glossary import apply_corrections, load_corrections, remove_correction, save_correction


def test_longest_original_match_wins() -> None:
    corrections = [
        {"term": "바텀", "replacement": "봇"},
        {"term": "바텀라인", "replacement": "바텀 라인"},
        {"term": "a+", "replacement": r"\1"},
    ]
    assert apply_corrections("바텀라인과 바텀 A+", corrections) == r"바텀 라인과 봇 \1"


def test_longer_match_can_start_later() -> None:
    corrections = [
        {"term": "ab", "replacement": "X"},
        {"term": "bcd", "replacement": "Y"},
    ]
    assert apply_corrections("abcd", corrections) == "aY"


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "studio.json"
    assert load_corrections(path) == []
    assert not remove_correction(path, "bot")
    save_correction(path, "bot", "봇")
    save_correction(path, "BOT", "바텀")
    expected = [{"term": "bot", "replacement": "바텀"}]
    assert load_corrections(path) == expected
    assert json.loads(path.read_text(encoding="utf-8")) == {"corrections": expected}
    assert remove_correction(path, "bot")
    assert not remove_correction(path, "bot")
    assert load_corrections(path) == []


def test_load_seed_categories_missing_file_returns_empty(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(glossary, "_SEED_PATH", tmp_path / "missing.json")
    assert glossary.load_seed_categories() == {}


def test_import_seed_adds_new_terms_and_skips_existing(tmp_path: Path, monkeypatch) -> None:
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"games": {"demo": {"label": "데모", "terms": ["a", "b"], "corrections": [
        {"term": "노 플", "replacement": "노플"}, {"term": "존 야", "replacement": "존야"}]}}}),
        encoding="utf-8")
    monkeypatch.setattr(glossary, "_SEED_PATH", seed)
    assert glossary.load_seed_categories() == {"demo": {"label": "데모", "terms": 2, "corrections": 2}}

    path = tmp_path / "org.json"
    assert glossary.import_seed(path, "demo") == 2
    assert load_corrections(path) == [
        {"term": "노 플", "replacement": "노플"}, {"term": "존 야", "replacement": "존야"}]
    # A second import adds nothing new; a pre-existing custom replacement is preserved.
    save_correction(path, "노 플", "사용자교정")
    assert glossary.import_seed(path, "demo") == 0
    assert load_corrections(path)[0] == {"term": "노 플", "replacement": "사용자교정"}


def test_import_seed_rejects_unknown_category(tmp_path: Path, monkeypatch) -> None:
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"games": {}}), encoding="utf-8")
    monkeypatch.setattr(glossary, "_SEED_PATH", seed)
    with pytest.raises(KeyError):
        glossary.import_seed(tmp_path / "org.json", "missing")
