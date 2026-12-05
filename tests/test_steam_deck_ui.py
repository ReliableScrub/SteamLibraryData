"""Steam Deck UI/filter regression tests (no live Steam requests)."""

from types import SimpleNamespace

import pytest

from ui.deck_compatibility import matches_steam_deck_filter, steam_deck_status
from ui.recommendations.filter_panel import RecommendationsFilterPanel


@pytest.mark.parametrize("checked,category,expected", [
    (False, None, "Not Checked"),
    (False, 0, "Not Checked"),
    (True, 0, "Unknown"),
    (True, 1, "Unsupported"),
    (True, 2, "Playable"),
    (True, 3, "Verified"),
])
def test_deck_rating_status_and_filters(checked, category, expected):
    game = SimpleNamespace(steam_deck_checked=checked,
                           steam_deck_compat_category=category)
    assert steam_deck_status(game) == expected
    assert matches_steam_deck_filter(game, "Any")
    assert matches_steam_deck_filter(game, expected)
    assert all(not matches_steam_deck_filter(game, other)
               for other in ("Verified", "Playable", "Unsupported", "Unknown", "Not Checked")
               if other != expected)


def test_recommendations_deck_filter_clears(qapp):
    panel = RecommendationsFilterPanel()
    try:
        assert not panel.has_active_filters()
        panel.steam_deck_filter.setCurrentText("Verified")
        assert panel.has_active_filters()
        panel.clear_filters()
        assert panel.steam_deck_filter.currentText() == "Any"
        assert not panel.has_active_filters()
    finally:
        panel.close()
        panel.deleteLater()
        qapp.processEvents()


def test_library_deck_filter_saves_restores_and_clears(qapp):
    from ui.library.filter_panel import LibraryFilterPanel

    panel = LibraryFilterPanel([], {"Normal": {}}, ())
    try:
        panel.steam_deck_filter.setCurrentText("Playable")
        assert panel.view_settings()["advanced_filters"]["steam_deck_mode"] == "Playable"
        panel.clear_advanced_filters()
        assert panel.steam_deck_filter.currentText() == "Any"
        panel.restore({"advanced_filters": {"steam_deck_mode": "Verified"}})
        assert panel.steam_deck_filter.currentText() == "Verified"
        panel.clear_filters()
        assert panel.steam_deck_filter.currentText() == "Any"
    finally:
        panel.close()
        panel.deleteLater()
        qapp.processEvents()
