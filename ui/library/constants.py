
"""Library-specific display and Steam feature configuration."""

LIBRARY_DISPLAY_PRESETS = {
    "Compact": {
        "table_font": 11, "header_font": 13, "row_height": 30,
        "detail_font": 11, "title_narrow": 15, "title_wide": 17,
    },
    "Normal": {
        "table_font": 12, "header_font": 14, "row_height": 36,
        "detail_font": 12, "title_narrow": 16, "title_wide": 18,
    },
    "Large": {
        "table_font": 14, "header_font": 16, "row_height": 46,
        "detail_font": 14, "title_narrow": 18, "title_wide": 20,
    },
}

DEFAULT_LIBRARY_DISPLAY_SIZE = "Normal"


STEAM_FEATURE_GROUPS = (
    ("Play Modes & Multiplayer", (1, 2, 9, 36, 37, 38, 39, 47, 48, 49,)),
    ("Controller & Remote Play", (18, 28, 41, 42, 43, 44, 59, 60,)),
    ("Steam Services & QoL", (22, 23, 62, 63,)),
    ("Community & Creation", (30,)),
    ("Display Features", (61,)),
    ("Accessibility - Gameplay", (78, 79,)),
    ("Accessibility - Visual", (64, 65, 66, 67, 81, 82,)),
    ("Accessibility - Audio", (13, 68, 69, 70, 71,)),
    ("Accessibility - Input", (72, 73, 74, 75, 76, 77, 80,)),
)


DEFAULT_LIBRARY_COLUMN_WIDTHS = (
    320,  # Game
    110,  # Status
    120,  # Steam Playtime
    130,  # Last Played
    90,   # Rating
    150,  # HLTB Time
    120,  # Achievements
    130,  # Steam Type
)
