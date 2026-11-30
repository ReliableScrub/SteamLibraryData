"""Choose diverse high-scoring titles from saved recommendations."""


def game_feature_keys(game):
    features = {f"genre:{genre.casefold()}" for genre in (game.genres or []) if genre}
    features.update(f"tag:{tag.casefold()}" for tag in (game.tags or {}) if tag)
    return features


def maximum_feature_overlap(candidate_record, selected_records, games_by_id):
    candidate = games_by_id.get(candidate_record["app_id"])
    if candidate is None:
        return 1.0
    candidate_features = game_feature_keys(candidate)
    if not candidate_features:
        return 1.0

    highest = 0.0
    for record in selected_records:
        other = games_by_id.get(record["app_id"])
        if other is None:
            continue
        other_features = game_feature_keys(other)
        if not other_features:
            continue
        union = candidate_features | other_features
        if union:
            highest = max(highest, len(candidate_features & other_features) / len(union))
    return highest


def select_for_you_records(eligible, games_by_id, limit=10):
    """Retain top picks, then favor variety within the top 20 remaining scores."""
    if not eligible:
        return []

    eligible = sorted(eligible, key=lambda record: record["score"], reverse=True)
    selected = []
    selected_ids = set()

    for record in eligible:
        if record["match_tier"] != "top_pick":
            continue
        if len(selected) >= limit:
            break
        selected.append(record)
        selected_ids.add(record["app_id"])

    remaining = [record for record in eligible if record["app_id"] not in selected_ids]
    while remaining and len(selected) < limit:
        if not selected:
            chosen = remaining[0]
        else:
            chosen = min(
                remaining[:20],
                key=lambda record: (
                    maximum_feature_overlap(record, selected, games_by_id),
                    -record["score"],
                ),
            )
        selected.append(chosen)
        selected_ids.add(chosen["app_id"])
        remaining.remove(chosen)
    return selected
