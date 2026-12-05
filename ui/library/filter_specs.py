"""Describe active Library filters and how each chip clears its selection."""

from api.steam_api import STEAM_FEATURE_CATEGORIES


def active_filter_specs(panel):
    """Return ordered (label, callback) pairs for the active Library filters."""
    specs = []

    def add_combo(title, combo, default):
        value = combo.currentText()
        if value != default:
            specs.append((f"{title}: {value}", lambda checked=False, c=combo, d=default: c.setCurrentText(d)))

    search_text = panel.search_box.text().strip()
    if search_text:
        specs.append((f'Search: "{search_text}"', lambda checked=False: panel.search_box.clear()))

    add_combo("Status", panel.status_filter, "All")
    add_combo("Type", panel.type_filter, "All Types")
    add_combo("Install", panel.install_filter, "Any Install State")
    add_combo("Steam Deck", panel.steam_deck_filter, "Any")

    if panel.hide_completed_button.isChecked():
        specs.append(("Hide Completed", lambda checked=False: panel.hide_completed_button.setChecked(False)))

    minimum, maximum = panel.hltb_min_filter.value(), panel.hltb_max_filter.value()
    if minimum > 0 or maximum > 0:
        lower = f"{minimum:g}h" if minimum > 0 else "Min"
        upper = f"{maximum:g}h" if maximum > 0 else "Max"
        metric = panel.hltb_metric_filter.currentText()
        specs.append((f"HLTB {metric}: {lower}–{upper}", lambda checked=False: panel._clear_hltb_range()))

    for kind, title, values in (
        ("game_genre", "Genre", panel.genre_tag_filter.selected_game_genres()),
        ("software_genre", "Software genre", panel.genre_tag_filter.selected_software_genres()),
        ("tag", "Tag", panel.genre_tag_filter.selected_tags()),
    ):
        for value in values:
            specs.append((f"{title}: {value}", lambda checked=False, k=kind, v=value:
                          panel.genre_tag_filter.remove_filter(k, v)))

    add_combo("Rating", panel.rating_filter, "All Ratings")
    add_combo("Reception", panel.reception_filter, "All Reception")

    achievement = panel.achievement_filter.currentText()
    if achievement != "Any":
        label = achievement
        if achievement == "At least % unlocked":
            label = f"At least {panel.achievement_percent_filter.value()}% unlocked"
        elif achievement == "Remaining at most":
            label = f"{panel.achievement_remaining_filter.value()} remaining at most"
        specs.append((f"Achievements: {label}", lambda checked=False:
                      panel._clear_advanced_mode(panel.achievement_filter)))

    playtime = panel.playtime_hltb_filter.currentText()
    if playtime != "Any":
        label = (f"{panel.playtime_hltb_percent_filter.value()}% of Completionist"
                 if playtime == "Custom % of Completionist" else playtime)
        specs.append((f"Playtime vs HLTB: {label}", lambda checked=False:
                      panel._clear_advanced_mode(panel.playtime_hltb_filter)))

    for title, control in (
        ("Last played", panel.last_played_filter),
        ("Data", panel.data_completeness_filter),
    ):
        if control.currentText() != "Any":
            specs.append((f"{title}: {control.currentText()}",
                          lambda checked=False, c=control: panel._clear_advanced_mode(c)))

    if panel._selected_steam_features:
        names = [STEAM_FEATURE_CATEGORIES[id_] for id_ in sorted(panel._selected_steam_features)
                 if id_ in STEAM_FEATURE_CATEGORIES]
        specs.append(("Features: " + ", ".join(names),
                      lambda checked=False: panel._set_steam_features(set())))

    return specs