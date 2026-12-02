"""SteamLibraryData consolidated tests: domain recommendations.

All tests use controlled responses or temporary paths; no live Steam account required.
"""

import pytest
from game import Game
from game_classification import GameClassifier, canonical_genre_name
import math
from recommendations.features import build_content_features, cosine_similarity
from recommendations.feedback import (
    FeedbackSignal, PlaytimeRatios, achievement_progress, combine_implicit_feedback,
    explicit_rating_feedback, final_feedback, implicit_feedback,
    manual_status_feedback, playtime_ratios,
)
from recommendations.neighbors import (
    collect_positive_references, find_positive_neighbors,
    score_unplayed_games as score_neighbor_games, support_adjusted_similarity,
)
from recommendations.profile import build_preference_profile
from recommendations.similar import SimilarGameIndex
from types import SimpleNamespace
from game_classification import GameClassifier
from recommendations.baseline import PUBLIC_RECEPTION_MIN_REVIEWS
from ui.game_display import (
    description_text, public_reception_text, reception_badge, status_badge_tone,
)
from ui.library_filtering import (
    LibraryFilterState, filter_library_games, matches_hltb_range,
    matches_install_state, matches_library_type,
)



# ========================================================================
# Game rules and classification
# ========================================================================

def make_domain_game(
    app_id,
    name,
    *,
    steam_type="unknown",
    metadata_checked=True,
    genres=None,
    tags=None,
):
    return Game(
        app_id=app_id,
        name=name,
        playtime_minutes=0,
        steam_type=steam_type,
        classification_updated_at=1,
        metadata_checked=metadata_checked,
        genres=list(genres or []),
        tags=dict(tags or {}),
    )


@pytest.mark.parametrize(
    ("name", "steam_type", "expected"),
    [
        ("Some Game Public Beta", "game", True),
        ("Some Game Test Server", "game", True),
        ("Magicka 2 Spell Balance Beta", "unknown", True),
        ("Skullgirls Endless Beta", "unknown", True),
        ("Some Game Playtest", "game", True),
        ("Released Game Beta", "game", False),
        ("Alpha Protocol", "unknown", False),
        ("Beta Protocol", "unknown", False),
        ("Beta", "unknown", False),
    ],
)
def test_test_build_detection_avoids_generic_alpha_beta_false_positives(
    name,
    steam_type,
    expected,
):
    game = Game(
        app_id=1,
        name=name,
        playtime_minutes=0,
        steam_type=steam_type,
    )

    assert game.is_test_build() is expected


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (
            {
                "manual_status": "Completed",
                "playtime_2weeks_minutes": 60,
            },
            "Completed",
        ),
        (
            {
                "manual_status": "Dropped",
                "achievement_total": 10,
                "achievements_unlocked": 10,
            },
            "Dropped",
        ),
        (
            {
                "manual_status": "On Hold",
                "playtime_2weeks_minutes": 60,
            },
            "On Hold",
        ),
        (
            {
                "achievement_total": 10,
                "achievements_unlocked": 10,
                "playtime_2weeks_minutes": 60,
            },
            "Completed",
        ),
        (
            {
                "playtime_minutes": 120,
                "playtime_2weeks_minutes": 30,
            },
            "Playing",
        ),
        (
            {
                "playtime_minutes": 0,
            },
            "Backlog",
        ),
        (
            {
                "playtime_minutes": 120,
            },
            "Inactive",
        ),
    ],
)
def test_effective_status_precedence(values, expected):
    values = dict(values)
    playtime_minutes = values.pop("playtime_minutes", 0)

    game = Game(
        app_id=1,
        name="Status Test",
        playtime_minutes=playtime_minutes,
        **values,
    )

    assert game.effective_status() == expected


def test_preferred_hltb_time_uses_most_complete_available_metric():
    game = Game(
        app_id=1,
        name="HLTB Test",
        playtime_minutes=0,
        hltb_main=10,
        hltb_main_extra=15,
        hltb_all_styles=18,
        hltb_completionist=25,
    )

    assert game.preferred_hltb_time() == 25

    game.hltb_completionist = None
    assert game.preferred_hltb_time() == 18

    game.hltb_all_styles = None
    assert game.preferred_hltb_time() == 15

    game.hltb_main_extra = None
    assert game.preferred_hltb_time() == 10


def test_hltb_review_requires_a_complete_confident_match():
    game = Game(
        app_id=1,
        name="HLTB Review",
        playtime_minutes=0,
    )

    assert not game.hltb_needs_review()

    game.hltb_checked = True
    assert game.hltb_needs_review()

    game.hltb_match_name = "Matched Game"
    assert game.hltb_needs_review()

    game.hltb_similarity = 0.79
    assert game.hltb_needs_review()

    game.hltb_similarity = 0.80
    assert not game.hltb_needs_review()


def test_game_keeps_store_description_field():
    game = Game(
        app_id=1,
        name="Description Test",
        playtime_minutes=0,
        steam_short_description="A short Steam description.",
    )

    assert game.steam_short_description == "A short Steam description."


def test_unknown_with_software_exclusive_genre_is_inferred_as_software():
    games = [
        make_domain_game(
            1,
            "Known Game",
            steam_type="game",
            genres=["Action"],
        ),
        make_domain_game(
            2,
            "Known Tool",
            steam_type="software",
            genres=["Utilities"],
        ),
        make_domain_game(
            3,
            "Mystery Tool",
            genres=["Utilities"],
        ),
    ]

    classifier = GameClassifier(games)
    mystery = games[2]

    assert classifier.inferred_steam_type(mystery) == "software"
    assert classifier.display_steam_type(mystery) == "Unknown (Software)"
    assert not classifier.is_backlog_eligible(mystery)


def test_unknown_with_software_exclusive_tag_is_inferred_as_software():
    games = [
        make_domain_game(
            1,
            "Known Game",
            steam_type="game",
            tags={"Singleplayer": 100},
        ),
        make_domain_game(
            2,
            "Known Tool",
            steam_type="software",
            tags={"Utilities": 100},
        ),
        make_domain_game(
            3,
            "Mystery Tool",
            tags={"Utilities": 50},
        ),
    ]

    classifier = GameClassifier(games)

    assert classifier.inferred_steam_type(games[2]) == "software"
    assert not classifier.is_backlog_eligible(games[2])


def test_feature_shared_by_game_and_software_is_not_software_exclusive():
    games = [
        make_domain_game(
            1,
            "Known Game",
            steam_type="game",
            genres=["Utilities"],
        ),
        make_domain_game(
            2,
            "Known Tool",
            steam_type="software",
            genres=["Utilities"],
        ),
        make_domain_game(
            3,
            "Mystery Entry",
            genres=["Utilities"],
        ),
    ]

    classifier = GameClassifier(games)

    assert "utilities" not in classifier.software_exclusive_genre_keys
    assert classifier.inferred_steam_type(games[2]) == "game"
    assert classifier.display_steam_type(games[2]) == "Unknown (Game)"
    assert classifier.is_backlog_eligible(games[2])


def test_metadata_checked_unknown_without_software_evidence_becomes_game():
    game = make_domain_game(
        1,
        "Mystery RPG",
        genres=["RPG"],
        tags={"Story Rich": 100},
    )

    classifier = GameClassifier([game])

    assert classifier.inferred_steam_type(game) == "game"
    assert classifier.display_steam_type(game) == "Unknown (Game)"
    assert classifier.is_backlog_eligible(game)


def test_unchecked_unknown_stays_unknown_and_remains_eligible():
    game = make_domain_game(
        1,
        "Unchecked Entry",
        metadata_checked=False,
    )

    classifier = GameClassifier([game])

    assert classifier.inferred_steam_type(game) == "unknown"
    assert classifier.display_steam_type(game) == "Unknown"
    assert classifier.is_backlog_eligible(game)


@pytest.mark.parametrize(
    ("steam_type", "expected_label"),
    [
        ("software", "Software"),
        ("dlc", "DLC"),
        ("video", "Video"),
        ("hardware", "Hardware"),
    ],
)
def test_known_non_backlog_types_are_not_eligible(
    steam_type,
    expected_label,
):
    game = make_domain_game(
        1,
        "Non-game Entry",
        steam_type=steam_type,
    )

    classifier = GameClassifier([game])

    assert classifier.inferred_steam_type(game) == steam_type
    assert classifier.display_steam_type(game) == expected_label
    assert not classifier.is_backlog_eligible(game)


def test_known_game_is_backlog_eligible():
    game = make_domain_game(
        1,
        "Released Game",
        steam_type="game",
    )

    classifier = GameClassifier([game])

    assert classifier.inferred_steam_type(game) == "game"
    assert classifier.display_steam_type(game) == "Game"
    assert classifier.is_backlog_eligible(game)


@pytest.mark.parametrize(
    ("name", "steam_type", "expected_label"),
    [
        (
            "Some Game Public Beta",
            "game",
            "Test / Beta",
        ),
        (
            "Some Game Test Server",
            "game",
            "Test / Beta",
        ),
        (
            "Skullgirls Endless Beta",
            "unknown",
            "Unknown (Test / Beta)",
        ),
    ],
)
def test_test_builds_are_never_backlog_eligible(
    name,
    steam_type,
    expected_label,
):
    game = make_domain_game(
        1,
        name,
        steam_type=steam_type,
    )

    classifier = GameClassifier([game])

    assert classifier.inferred_steam_type(game) == "test"
    assert classifier.display_steam_type(game) == expected_label
    assert not classifier.is_backlog_eligible(game)


def test_free_to_play_genre_is_canonicalized_consistently():
    assert canonical_genre_name("free to play") == "Free To Play"
    assert canonical_genre_name("  Free   To   Play  ") == "Free To Play"


# ========================================================================
# Recommendation scoring and similarity
# ========================================================================

def test_content_features_include_weighted_genres_tags_and_normalize(make_game):
    game = make_game(
        1,
        "Test RPG",
        genres=["RPG"],
        tags={
            "Story Rich": 100,
            "Fantasy": 25,
        },
    )

    vector = build_content_features([game])[1]

    assert "genre:RPG" in vector
    assert "tag:Story Rich" in vector
    assert "tag:Fantasy" in vector
    assert vector["tag:Story Rich"] > vector["tag:Fantasy"]

    magnitude = math.sqrt(sum(value * value for value in vector.values()))
    assert magnitude == pytest.approx(1.0)


def test_rare_tag_gets_more_weight_than_common_tag(make_game):
    games = [
        make_game(1, "One", tags={"Common": 100, "Rare": 100}),
        make_game(2, "Two", tags={"Common": 100}),
        make_game(3, "Three", tags={"Common": 100}),
    ]

    vector = build_content_features(games)[1]

    assert vector["tag:Rare"] > vector["tag:Common"]


def test_cosine_similarity_handles_same_unrelated_and_empty_vectors():
    vector = {
        "tag:RPG": 0.6,
        "tag:Fantasy": 0.8,
    }

    assert cosine_similarity(vector, vector) == pytest.approx(1.0)
    assert cosine_similarity(vector, {"tag:Racing": 1.0}) == pytest.approx(0.0)
    assert cosine_similarity(vector, {}) == 0.0


@pytest.mark.parametrize(
    ("rating", "expected"),
    [
        (1, -1.0),
        (2, -0.5),
        (3, 0.0),
        (4, 0.5),
        (5, 1.0),
    ],
)
def test_explicit_rating_feedback_mapping(rating, expected):
    assert explicit_rating_feedback(rating) == FeedbackSignal(
        score=expected,
        confidence=1.0,
    )


@pytest.mark.parametrize("rating", [0, 6, -1])
def test_explicit_rating_rejects_invalid_values(rating):
    with pytest.raises(ValueError):
        explicit_rating_feedback(rating)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("Completed", FeedbackSignal(score=0.35, confidence=0.30)),
        ("Dropped", FeedbackSignal(score=-0.45, confidence=0.35)),
        ("On Hold", None),
        (None, None),
    ],
)
def test_manual_status_feedback_mapping(status, expected):
    assert manual_status_feedback(status) == expected


def test_achievement_progress_validates_and_calculates():
    assert achievement_progress(100, 25) == pytest.approx(0.25)
    assert achievement_progress(40, 40) == pytest.approx(1.0)
    assert achievement_progress(None, None) is None
    assert achievement_progress(0, 0) is None

    with pytest.raises(ValueError):
        achievement_progress(10, 11)


def test_playtime_ratios_preserve_available_hltb_metrics():
    ratios = playtime_ratios(
        playtime_minutes=600,
        hltb_main=5,
        hltb_main_extra=10,
        hltb_completionist=20,
        hltb_all_styles=None,
    )

    assert ratios == PlaytimeRatios(
        main_story=pytest.approx(2.0),
        main_extra=pytest.approx(1.0),
        completionist=pytest.approx(0.5),
        all_styles=None,
    )


def test_implicit_feedback_requires_meaningful_play_and_combines_signals():
    assert (
        implicit_feedback(
            playtime_minutes=0,
            hltb_main=10,
            hltb_main_extra=20,
            hltb_completionist=30,
            hltb_all_styles=15,
            achievement_total=100,
            achievements_unlocked=50,
        )
        is None
    )

    feedback = implicit_feedback(
        playtime_minutes=600,
        hltb_main=8,
        hltb_main_extra=12,
        hltb_completionist=20,
        hltb_all_styles=10,
        achievement_total=40,
        achievements_unlocked=20,
    )

    assert feedback is not None
    assert feedback.score > 0
    assert 0 < feedback.confidence <= 0.60

    combined = combine_implicit_feedback(
        FeedbackSignal(score=0.50, confidence=0.40),
        FeedbackSignal(score=0.50, confidence=0.40),
        None,
    )

    assert combined.score == pytest.approx(0.50)
    assert combined.confidence > 0.40


def test_explicit_rating_overrides_implicit_feedback():
    feedback = final_feedback(
        rating=1,
        manual_status="Completed",
        playtime_minutes=100 * 60,
        hltb_main=10,
        hltb_main_extra=20,
        hltb_completionist=30,
        hltb_all_styles=15,
        achievement_total=100,
        achievements_unlocked=100,
    )

    assert feedback == FeedbackSignal(
        score=-1.0,
        confidence=1.0,
    )


def test_game_without_feedback_returns_none():
    assert (
        final_feedback(
            rating=None,
            manual_status=None,
            playtime_minutes=0,
            hltb_main=None,
            hltb_main_extra=None,
            hltb_completionist=None,
            hltb_all_styles=None,
            achievement_total=None,
            achievements_unlocked=None,
        )
        is None
    )


def test_preference_profile_points_toward_liked_content(make_game):
    games = [
        make_game(
            1,
            "Liked RPG",
            rating=5,
            playtime_minutes=600,
            genres=["RPG"],
            tags={"Turn-Based": 100, "Story Rich": 80},
        ),
        make_game(
            2,
            "Disliked Racer",
            rating=1,
            playtime_minutes=600,
            genres=["Racing"],
            tags={"Driving": 100, "Sports": 80},
        ),
        make_game(
            3,
            "RPG Candidate",
            genres=["RPG"],
            tags={"Turn-Based": 100, "Story Rich": 80},
        ),
        make_game(
            4,
            "Racing Candidate",
            genres=["Racing"],
            tags={"Driving": 100, "Sports": 80},
        ),
    ]

    vectors = build_content_features(games)
    profile = build_preference_profile(games, vectors)

    rpg_score = cosine_similarity(profile, vectors[3])
    racing_score = cosine_similarity(profile, vectors[4])

    assert rpg_score > 0
    assert racing_score < 0
    assert rpg_score > racing_score


@pytest.mark.parametrize(
    ("shared_count", "expected"),
    [
        (1, 0.1),
        (5, 0.5),
        (10, 1.0),
        (20, 1.0),
    ],
)
def test_support_adjustment_caps_at_full_similarity(shared_count, expected):
    assert support_adjusted_similarity(1.0, shared_count) == pytest.approx(expected)


def test_neighbors_use_only_positive_played_references_and_rank_similarity(make_game):
    games = [
        make_game(1, "Closest", rating=4, playtime_minutes=600),
        make_game(2, "Second", rating=5, playtime_minutes=600),
        make_game(3, "Disliked", rating=1, playtime_minutes=600),
        make_game(4, "Unplayed", rating=5),
    ]

    vectors = {
        1: {"tag:A": 0.9, "tag:B": 0.1},
        2: {"tag:A": 0.7, "tag:B": 0.3},
        3: {"tag:A": 1.0},
        4: {"tag:A": 1.0},
    }

    references = collect_positive_references(games, vectors)

    assert {reference.app_id for reference in references} == {1, 2}

    neighbors = find_positive_neighbors(
        {"tag:A": 1.0, "tag:B": 0.0},
        references,
        limit=2,
    )

    assert [neighbor.app_id for neighbor in neighbors] == [1, 2]
    assert neighbors[0].adjusted_similarity > neighbors[1].adjusted_similarity


def test_neighbor_scoring_returns_requested_neighborhood(make_game):
    games = [
        make_game(1, "A", rating=5, playtime_minutes=600),
        make_game(2, "B", rating=5, playtime_minutes=600),
        make_game(3, "C", rating=4, playtime_minutes=600),
        make_game(4, "Candidate"),
    ]

    vectors = {
        1: {"tag:RPG": 1.0, "tag:A": 0.8},
        2: {"tag:RPG": 1.0, "tag:B": 0.8},
        3: {"tag:RPG": 1.0, "tag:C": 0.8},
        4: {
            "tag:RPG": 1.0,
            "tag:A": 0.5,
            "tag:B": 0.5,
            "tag:C": 0.5,
        },
    }

    scores = score_neighbor_games(
        games,
        vectors,
        neighbor_count=3,
    )

    assert len(scores) == 1
    assert scores[0].app_id == 4
    assert len(scores[0].neighbors) == 3
    assert scores[0].feedback_weighted_mean > 0


def test_similar_games_rank_content_and_default_to_unplayed(make_game):
    games = [
        make_game(
            1,
            "Reference",
            playtime_minutes=600,
            genres=["RPG"],
            tags={"Fantasy": 100, "Open World": 90, "Magic": 80},
        ),
        make_game(
            2,
            "Strong Unplayed Match",
            genres=["RPG"],
            tags={"Fantasy": 100, "Open World": 90, "Magic": 80},
        ),
        make_game(
            3,
            "Weak Unplayed Match",
            genres=["RPG"],
            tags={"Fantasy": 100},
        ),
        make_game(
            4,
            "Played Match",
            playtime_minutes=120,
            genres=["RPG"],
            tags={"Fantasy": 100, "Open World": 90, "Magic": 80},
        ),
    ]

    scores = SimilarGameIndex(games).find_similar(1)

    assert [score.app_id for score in scores] == [2, 3]
    assert scores[0].adjusted_similarity > scores[1].adjusted_similarity


def test_similar_games_support_adjust_sparse_matches_and_merge_trait_names(make_game):
    games = [
        make_game(
            1,
            "Reference",
            playtime_minutes=600,
            genres=["RPG"],
            tags={"RPG": 100, "Fantasy": 80},
        ),
        make_game(
            2,
            "Candidate",
            genres=["RPG"],
            tags={"RPG": 100, "Fantasy": 80},
        ),
    ]

    score = SimilarGameIndex(games).find_similar(1)[0]

    assert score.similarity == pytest.approx(1.0)
    assert score.adjusted_similarity < score.similarity
    assert score.shared_traits.count("RPG") == 1
    assert "Fantasy" in score.shared_traits


# ========================================================================
# Library filters and shared presentation rules
# ========================================================================

@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("Backlog", "accent"),
        ("Playing", "accent"),
        ("Completed", "positive"),
        ("On Hold", "warning"),
        ("Dropped", "danger"),
        ("Inactive", "neutral"),
        ("Unknown", "neutral"),
    ],
)
def test_shared_status_badge_tone(status, expected):
    assert status_badge_tone(status) == expected


def test_shared_reception_missing_and_empty():
    missing = SimpleNamespace(steamspy_positive=None, steamspy_negative=None)
    empty = SimpleNamespace(steamspy_positive=0, steamspy_negative=0)

    assert reception_badge(missing) == ("RECEPTION UNKNOWN", "neutral")
    assert public_reception_text(missing) == "Not fetched"

    assert reception_badge(empty) == ("NO REVIEWS", "neutral")
    assert public_reception_text(empty) == "No reviews"


def test_shared_reception_positive():
    count = max(PUBLIC_RECEPTION_MIN_REVIEWS, 1)
    game = SimpleNamespace(steamspy_positive=count, steamspy_negative=0)

    assert reception_badge(game) == ("100% POSITIVE", "positive")
    assert public_reception_text(game) == f"100% positive ({count:,} reviews)"


def test_shared_reception_low_sample_warning():
    if PUBLIC_RECEPTION_MIN_REVIEWS <= 1:
        pytest.skip("The reception threshold does not permit a smaller positive sample.")

    game = SimpleNamespace(steamspy_positive=1, steamspy_negative=0)

    assert reception_badge(game) == ("100% POSITIVE", "warning")
    assert "Too few reviews" in public_reception_text(game)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        (None, "Loading Steam description..."),
        ("", "No Steam description is available."),
        ("A sample Steam description.", "A sample Steam description."),
    ],
)
def test_shared_description_text(description, expected):
    game = SimpleNamespace(steam_short_description=description)
    assert description_text(game) == expected


@pytest.mark.parametrize(
    ("installed", "selected", "expected"),
    [
        (True, "Installed", True),
        (False, "Installed", False),
        (None, "Installed", False),
        (False, "Not Installed", True),
        (None, "Not Installed", False),
        (None, "Any Install State", True),
    ],
)
def test_shared_install_filter(installed, selected, expected):
    game = make_domain_game(1, "Test Game", steam_type="game")
    game.installed = installed
    assert matches_install_state(game, selected) is expected


def test_shared_hltb_range_filter():
    game = make_domain_game(1, "Test Game", steam_type="game")
    game.hltb_main = 12.0

    assert matches_hltb_range(game, "Main Story", 5, 20)
    assert not matches_hltb_range(game, "Main Story", 15, 20)
    assert not matches_hltb_range(game, "Completionist", 5, 20)
    assert matches_hltb_range(game, "Completionist", 0, 0)


def test_library_filter_type_rules():
    game = make_domain_game(1, "Example Game", steam_type="game")
    classifier = GameClassifier([game])

    assert matches_library_type(game, "Game", classifier)
    assert not matches_library_type(game, "Software", classifier)


def test_library_filter_combines_conditions():
    first = make_domain_game(1, "First Game", steam_type="game")
    second = make_domain_game(2, "Second Game", steam_type="game")

    for game in (first, second):
        game.hltb_main = 12.0
        game.installed = True
        game.steam_features_checked = True
        game.steam_feature_ids = {2, 23}

    second.installed = False

    state = LibraryFilterState(
        status="Backlog",
        steam_type="Game",
        install_state="Installed",
        hltb_min=5,
        hltb_max=20,
        rating="★★★",
        steam_features=frozenset({23}),
    )

    result = filter_library_games(
        [first, second],
        state,
        GameClassifier([first, second]),
        lambda game: True,
        ratings={1: 3, 2: 3},
        now=1800000000,
    )

    assert [game.app_id for game in result] == [1]


def test_library_filter_achievement_thresholds():
    game = make_domain_game(1, "Test Game", steam_type="game")
    game.achievements_checked = True
    game.achievement_total = 20
    game.achievements_unlocked = 15

    assert LibraryFilterState(
        achievement_mode="At least % unlocked",
        achievement_percent=75,
    ).matches_achievement(game)

    assert not LibraryFilterState(
        achievement_mode="At least % unlocked",
        achievement_percent=80,
    ).matches_achievement(game)

    assert LibraryFilterState(
        achievement_mode="Remaining at most",
        achievement_remaining=5,
    ).matches_achievement(game)


def test_library_filter_missing_features():
    game = make_domain_game(1, "Test Game", steam_type="game")
    game.steam_features_checked = False
    game.steam_features_unavailable = False

    assert LibraryFilterState(
        completeness_mode="Missing Steam Features",
    ).matches_completeness(game)

    game.steam_features_unavailable = True
    assert not LibraryFilterState(
        completeness_mode="Missing Steam Features",
    ).matches_completeness(game)
