import json
import time

import requests

from game import Game
from local_steam import get_local_app_types

STORE_APP_LIST_URL = "https://api.steampowered.com/IStoreService/GetAppList/v1/"

STORE_APP_TYPE_FLAGS = {
    "game": "include_games",
    "dlc": "include_dlc",
    "software": "include_software",
    "video": "include_videos",
    "hardware": "include_hardware",
}

STORE_PAGE_SIZE = 50_000
STORE_REQUEST_TIMEOUT = 30
STORE_MAX_ATTEMPTS = 3
STEAM_API_VALIDATION_TIMEOUT = 10


STEAM_STORE_DETAILS_URL = "https://store.steampowered.com/api/appdetails"

STEAM_STORE_DETAILS_TIMEOUT = 20
STEAM_STORE_BROWSE_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
STEAM_DECK_REQUEST_TIMEOUT = 30
STEAM_DECK_BATCH_SIZE = 50

# Official compatibility levels, not Steam feature-category IDs.
STEAM_DECK_COMPAT_CATEGORIES = {
    0: "Unknown",
    1: "Unsupported",
    2: "Playable",
    3: "Verified",
}

STEAM_FEATURE_CATEGORIES = {
    1: "Multi-player",
    2: "Single-player",
    9: "Co-op",
    13: "Captions",
    18: "Partial Controller Support",
    22: "Steam Achievements",
    23: "Steam Cloud",
    28: "Full Controller Support",
    30: "Steam Workshop",
    36: "Online PvP",
    37: "Shared/Split Screen PvP",
    38: "Online Co-op",
    39: "Shared/Split Screen Co-op",
    41: "Remote Play on Phone",
    42: "Remote Play on Tablet",
    43: "Remote Play on TV",
    44: "Remote Play Together",
    47: "LAN PvP",
    48: "LAN Co-op",
    49: "PvP",
    59: "Steam Input API Supported",
    60: "Gamepad Preferred",
    61: "HDR",
    62: "Family Sharing",
    63: "Steam Timeline",
    64: "Adjustable Text Size",
    65: "Subtitle Options",
    66: "Color Alternatives",
    67: "Camera Comfort",
    68: "Custom Volume Controls",
    69: "Stereo Sound",
    70: "Surround Sound",
    71: "Narrated Game Menus",
    72: "Chat Speech-to-text",
    73: "Chat Text-to-speech",
    74: "Playable without Quick Time Events",
    75: "Keyboard Only Option",
    76: "Mouse Only Option",
    77: "Touch Only Option",
    78: "Adjustable Difficulty",
    79: "Save Anytime",
    80: "Playable at Your Own Pace",
    81: "Playable without Vision",
    82: "Contrast Controls",
}

class SteamApiKeyRejected(Exception):
    pass


class SteamApiValidationError(Exception):
    pass


class SteamClassificationCancelled(Exception):
    pass


class SteamApiError(RuntimeError):
    pass


class SteamRateLimitError(SteamApiError):
    pass


class SteamStoreDetailsUnavailable(SteamApiError):
    """Store explicitly reports no available listing for this AppID."""
    pass


class SteamUnavailableError(SteamApiError):
    pass


class SteamResponseError(SteamApiError):
    pass


def get_game_image_url(app_id):
    return f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg"


def _get_steam_json(
    url,
    steam_api_key,
    *,
    params=None,
    timeout=30,
    session=None,
):
    requester = session if session is not None else requests

    try:
        response = requester.get(
            url,
            headers={
                "x-webapi-key": steam_api_key,
            },
            params=params,
            timeout=timeout,
        )

    except requests.Timeout as error:
        raise SteamUnavailableError(
            "Steam did not respond in time. Try again later."
        ) from error

    except requests.ConnectionError as error:
        raise SteamUnavailableError(
            "Could not connect to Steam. Check your internet connection."
        ) from error

    except requests.RequestException as error:
        raise SteamApiError("The Steam request could not be completed.") from error

    if response.status_code in (401, 403):
        raise SteamApiKeyRejected(
            "Steam rejected your Web API key. You either miswrote it or it's not working."
        )

    if response.status_code == 429:
        raise SteamRateLimitError(
            "Steam is temporarily rate-limiting requests. Try again later."
        )

    if 500 <= response.status_code < 600:
        raise SteamUnavailableError(
            "Steam's Web API is currently unavailable. Try again later."
        )

    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        raise SteamApiError(f"Steam returned HTTP {response.status_code}.") from error

    try:
        data = response.json()
    except ValueError as error:
        raise SteamResponseError("Steam returned an unexpected response.") from error

    if not isinstance(data, dict):
        raise SteamResponseError("Steam returned an unexpected response.")

    return data


def parse_store_feature_ids(payload, app_id):
    """Parse one successful appdetails response; reject ambiguous/missing data.

    Returns the recognized feature category IDs. Failure or an absent category
    list raises SteamResponseError rather than implying that features are absent.
    """
    if not isinstance(payload, dict):
        raise SteamResponseError("Steam Store returned an unexpected response.")

    result = payload.get(str(app_id))
    if not isinstance(result, dict):
        raise SteamResponseError(f"Steam Store returned malformed details for AppID {app_id}.")
    if result.get("success") is False:
        raise SteamStoreDetailsUnavailable(f"Steam Store details unavailable for AppID {app_id}.")
    if result.get("success") is not True:
        raise SteamResponseError(f"Steam Store returned an ambiguous response for AppID {app_id}.")

    data = result.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("categories"), list):
        raise SteamResponseError(f"Steam Store categories unavailable for AppID {app_id}.")

    ids = set()
    for category in data["categories"]:
        if not isinstance(category, dict):
            raise SteamResponseError("Steam Store returned malformed feature categories.")
        value = category.get("id")
        if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit():
            raise SteamResponseError("Steam Store returned malformed feature category IDs.")
        category_id = int(value)
        if category_id in STEAM_FEATURE_CATEGORIES:
            ids.add(category_id)
    return ids

def get_store_feature_ids(app_id, session=None):
    """Fetch public Steam Store feature categories (no Steam Web API key).

    Intended for a paced, cancellable background worker. Do not call on the
    GUI thread or in an unthrottled owned-library loop.
    """
    if isinstance(app_id, bool) or not isinstance(app_id, int) or app_id <= 0:
        raise ValueError("AppID must be a positive integer.")

    requester = session if session is not None else requests
    try:
        response = requester.get(
            STEAM_STORE_DETAILS_URL,
            params={"appids": app_id, "l": "english"},
            timeout=STEAM_STORE_DETAILS_TIMEOUT,
        )
    except (requests.Timeout, requests.ConnectionError) as error:
        raise SteamUnavailableError("Could not reach Steam Store.") from error
    except requests.RequestException as error:
        raise SteamApiError("Steam Store request failed.") from error

    if response.status_code == 429:
        raise SteamRateLimitError("Steam Store rate limit reached.")
    if response.status_code in (403, 503) or 500 <= response.status_code < 600:
        raise SteamUnavailableError(f"Steam Store returned HTTP {response.status_code}.")
    try:
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        raise SteamResponseError("Steam Store returned an invalid response.") from error
    return parse_store_feature_ids(payload, app_id)


def parse_steam_deck_compatibilities(payload, requested_app_ids):
    """Return {AppID: category} for explicit, valid Store Browse results.

    Omitted items or missing platform fields are NOT reported as Unknown.
    Unknown is only returned when Steam explicitly supplies category 0.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("response"), dict):
        raise SteamResponseError("Steam returned an invalid Store Browse response.")

    store_items = payload["response"].get("store_items")
    if not isinstance(store_items, list):
        raise SteamResponseError("Steam did not provide a Store Browse items list.")

    requested = set(requested_app_ids)
    categories = {}
    for item in store_items:
        if not isinstance(item, dict):
            raise SteamResponseError("Steam returned a malformed Store Browse item.")

        # Skip unavailable Store items and non-application entries.
        if item.get("success") in (0, False) or item.get("item_type") not in (None, 0):
            continue

        app_id = item.get("appid")
        if type(app_id) is not int or app_id <= 0:
            app_id = item.get("id")

        if type(app_id) is not int or app_id <= 0:
            continue

        if app_id not in requested:
            raise SteamResponseError(f"Steam returned an unrequested AppID {app_id}.")

        if app_id in categories:
            raise SteamResponseError(f"Steam returned duplicate AppID {app_id}.")

        platforms = item.get("platforms")
        if platforms is None:
            continue  # No rating supplied; do not invent Unknown.
        if not isinstance(platforms, dict):
            raise SteamResponseError(f"Invalid platforms data for AppID {app_id}.")
        category = platforms.get("steam_deck_compat_category")
        if category is None:
            continue
        if type(category) is not int or category not in STEAM_DECK_COMPAT_CATEGORIES:
            raise SteamResponseError(
                f"Invalid Steam Deck compatibility rating for AppID {app_id}: {category!r}"
            )
        categories[app_id] = category

    return categories


def get_steam_deck_compatibilities(app_ids, session=None):
    """Fetch up to 50 Deck ratings from Steam Store Browse (no API key).

    This endpoint is not part of Valve's fully documented public Web API.
    Call from a paced background worker, not the Qt GUI thread.
    """
    app_ids = list(app_ids)
    if not app_ids:
        return {}
    if len(app_ids) > STEAM_DECK_BATCH_SIZE:
        raise ValueError(f"Steam Deck lookup accepts at most {STEAM_DECK_BATCH_SIZE} AppIDs.")
    if any(type(app_id) is not int or app_id <= 0 for app_id in app_ids):
        raise ValueError("Steam Deck lookup requires positive integer AppIDs.")
    if len(set(app_ids)) != len(app_ids):
        raise ValueError("Steam Deck lookup received duplicate AppIDs.")

    request = {
        "ids": [{"appid": app_id} for app_id in app_ids],
        "context": {"language": "english", "country_code": "US", "steam_realm": 1},
        "data_request": {"include_platforms": True},
    }
    requester = session if session is not None else requests
    try:
        response = requester.get(
            STEAM_STORE_BROWSE_ITEMS_URL,
            params={"input_json": json.dumps(request, separators=(",", ":"))},
            timeout=STEAM_DECK_REQUEST_TIMEOUT,
        )
    except (requests.Timeout, requests.ConnectionError) as error:
        raise SteamUnavailableError("Could not reach Steam Store Browse.") from error
    except requests.RequestException as error:
        raise SteamApiError("Steam Deck compatibility request failed.") from error

    if response.status_code == 429:
        raise SteamRateLimitError("Steam Store Browse rate limit reached.")
    if response.status_code in (403, 503) or 500 <= response.status_code < 600:
        raise SteamUnavailableError(f"Steam Store Browse returned HTTP {response.status_code}.")
    try:
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as error:
        raise SteamApiError("Steam Store Browse request was rejected.") from error
    except ValueError as error:
        raise SteamResponseError("Steam Store Browse returned invalid JSON.") from error

    return parse_steam_deck_compatibilities(payload, app_ids)


def _require_steam_nonnegative_int(value, field, app_id):
    if type(value) is not int or value < 0:
        raise SteamResponseError(
            f"Steam returned invalid {field} for AppID {app_id}: {value!r}"
        )
    return value


def get_owned_games(steam_id: str, steam_api_key: str) -> list[Game]:
    url = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"

    params = {
        "steamid": steam_id,
        "include_appinfo": True,
        "include_played_free_games": True,
    }

    data = _get_steam_json(
        url,
        steam_api_key,
        params=params,
        timeout=30,
    )

    response_data = data.get("response")

    if not isinstance(response_data, dict):
        raise SteamResponseError("Steam returned an unexpected library response.")

    game_count = response_data.get("game_count")
    if type(game_count) is not int or game_count < 0:
        raise SteamResponseError(
            "Steam returned an incomplete library response. Check your Game details privacy setting."
        )

    games = response_data.get("games")
    if games is None and game_count == 0:
        games = []

    if not isinstance(games, list) or len(games) != game_count:
        raise SteamResponseError(
            "Steam returned an incomplete owned-games list; the existing library was not changed."
        )

    game_list = []

    for game_data in games:
        if not isinstance(game_data, dict):
            raise SteamResponseError("Steam returned an invalid game entry in the owned-games list.")

        app_id = game_data.get("appid")
        name = game_data.get("name")

        if type(app_id) is not int or app_id <= 0:
            raise SteamResponseError(f"Steam returned an invalid AppID: {app_id!r}")
        if not isinstance(name, str) or not name.strip():
            raise SteamResponseError(f"Steam returned an invalid game name for AppID {app_id}")

        game = Game(
            app_id=app_id,
            name=name,
            playtime_minutes=_require_steam_nonnegative_int(
                game_data.get("playtime_forever", 0), "playtime_forever", app_id
            ),
            playtime_2weeks_minutes=_require_steam_nonnegative_int(
                game_data.get("playtime_2weeks", 0), "playtime_2weeks", app_id
            ),
            last_played_timestamp=_require_steam_nonnegative_int(
                game_data.get("rtime_last_played", 0), "rtime_last_played", app_id
            ),
        )
        game_list.append(game)

    return game_list


def _raise_if_classification_cancelled(cancel_requested):
    if cancel_requested is not None and cancel_requested():
        raise SteamClassificationCancelled()


def _get_store_app_list_page(
    session,
    steam_api_key,
    app_type,
    last_appid,
    cancel_requested=None,
):
    if app_type not in STORE_APP_TYPE_FLAGS:
        raise ValueError(f"Unknown Steam app type: {app_type}")

    request_data = {
        "include_games": False,
        "include_dlc": False,
        "include_software": False,
        "include_videos": False,
        "include_hardware": False,
        "last_appid": last_appid,
        "max_results": STORE_PAGE_SIZE,
    }

    request_data[STORE_APP_TYPE_FLAGS[app_type]] = True

    params = {
        "input_json": json.dumps(request_data),
    }

    for attempt in range(1, STORE_MAX_ATTEMPTS + 1):
        _raise_if_classification_cancelled(cancel_requested)

        try:
            data = _get_steam_json(
                STORE_APP_LIST_URL,
                steam_api_key,
                params=params,
                timeout=STORE_REQUEST_TIMEOUT,
                session=session,
            )

            response_data = data.get("response")

            if not isinstance(response_data, dict):
                raise SteamResponseError(
                    "Steam returned an unexpected classification response."
                )

            apps = response_data.get("apps", [])

            if not isinstance(apps, list):
                raise SteamResponseError(
                    "Steam returned an unexpected application list."
                )

            return response_data

        except (
            SteamRateLimitError,
            SteamUnavailableError,
        ):
            if attempt == STORE_MAX_ATTEMPTS:
                raise

            delay = 2 ** (attempt - 1)

            end_time = time.monotonic() + delay

            while time.monotonic() < end_time:
                _raise_if_classification_cancelled(cancel_requested)

                remaining = end_time - time.monotonic()

                time.sleep(min(0.2, remaining))


def _scan_store_app_type(
    session,
    steam_api_key,
    app_type,
    owned_app_ids,
    cancel_requested=None,
    progress_callback=None,
):
    if not owned_app_ids:
        return set()

    matched_app_ids = set()

    highest_owned_app_id = max(owned_app_ids)

    last_appid = 0
    page_number = 0

    while True:
        _raise_if_classification_cancelled(cancel_requested)

        response_data = _get_store_app_list_page(
            session=session,
            steam_api_key=steam_api_key,
            app_type=app_type,
            last_appid=last_appid,
            cancel_requested=cancel_requested,
        )

        page_number += 1

        apps = response_data.get("apps", [])

        for app in apps:
            if not isinstance(app, dict):
                continue

            app_id = app.get("appid")

            if not isinstance(app_id, int):
                continue

            if app_id in owned_app_ids:
                matched_app_ids.add(app_id)

        if progress_callback is not None:
            progress_callback(
                app_type,
                page_number,
                len(matched_app_ids),
            )

        if matched_app_ids == owned_app_ids:
            break

        if not response_data.get(
            "have_more_results",
            False,
        ):
            break

        next_last_appid = response_data.get("last_appid")

        if not isinstance(next_last_appid, int) or next_last_appid <= last_appid:
            raise RuntimeError("Steam GetAppList pagination did not advance correctly.")

        # Steam documents results as sorted by App ID.
        # Once the continuation point is beyond every
        # App ID we own, later pages cannot match anything.
        if next_last_appid >= highest_owned_app_id:
            break

        last_appid = next_last_appid

    return matched_app_ids


def classify_owned_apps(
    owned_app_ids,
    steam_api_key,
    cancel_requested=None,
    progress_callback=None,
):
    owned_app_ids = {
        app_id for app_id in owned_app_ids if isinstance(app_id, int) and app_id > 0
    }

    if not owned_app_ids:
        return {}

    matches_by_app_id = {app_id: set() for app_id in owned_app_ids}

    with requests.Session() as session:
        for app_type in STORE_APP_TYPE_FLAGS:
            _raise_if_classification_cancelled(cancel_requested)

            matched_app_ids = _scan_store_app_type(
                session=session,
                steam_api_key=steam_api_key,
                app_type=app_type,
                owned_app_ids=owned_app_ids,
                cancel_requested=cancel_requested,
                progress_callback=progress_callback,
            )

            for app_id in matched_app_ids:
                matches_by_app_id[app_id].add(app_type)

    classifications = {}

    for app_id, matched_types in matches_by_app_id.items():
        if len(matched_types) == 1:
            classifications[app_id] = next(iter(matched_types))

        elif len(matched_types) == 0:
            classifications[app_id] = "unknown"

        else:
            # Be conservative if Steam unexpectedly reports
            # the same App ID under multiple filtered types.
            classifications[app_id] = "unknown"

            print(
                f"Steam classification ambiguous for "
                f"AppID {app_id}: "
                f"{sorted(matched_types)}"
            )

    _raise_if_classification_cancelled(cancel_requested)

    unknown_app_ids = {
        app_id
        for app_id, steam_type in classifications.items()
        if steam_type == "unknown"
    }

    if unknown_app_ids:
        local_classifications = get_local_app_types(unknown_app_ids)

        for app_id, steam_type in local_classifications.items():
            classifications[app_id] = steam_type

    _raise_if_classification_cancelled(cancel_requested)

    return classifications


def validate_steam_api_key(steam_api_key):
    steam_api_key = str(steam_api_key).strip()

    if not steam_api_key:
        raise SteamApiKeyRejected("Steam API key cannot be empty.")

    request_data = {
        "include_games": True,
        "include_dlc": False,
        "include_software": False,
        "include_videos": False,
        "include_hardware": False,
        "last_appid": 0,
        "max_results": 1,
    }

    try:
        response = requests.get(
            STORE_APP_LIST_URL,
            headers={
                "x-webapi-key": steam_api_key,
            },
            params={
                "input_json": json.dumps(request_data),
            },
            timeout=STEAM_API_VALIDATION_TIMEOUT,
        )
    except requests.RequestException as error:
        raise SteamApiValidationError(
            "Steam could not be reached, so the API key could not be verified."
        ) from error

    if response.status_code in (401, 403):
        raise SteamApiKeyRejected(
            "Steam rejected this API key. Check that it was copied correctly "
            "and that it is a standard Steam Web API key."
        )

    if response.status_code == 429:
        raise SteamApiValidationError(
            "Steam temporarily rate-limited the validation request."
        )

    try:
        response.raise_for_status()
    except requests.RequestException as error:
        raise SteamApiValidationError(
            f"Steam returned HTTP {response.status_code} while validating the API key."
        ) from error

    try:
        data = response.json()
    except ValueError as error:
        raise SteamApiValidationError(
            "Steam returned an unexpected response while validating the API key."
        ) from error

    if not isinstance(data.get("response"), dict):
        raise SteamApiValidationError(
            "Steam returned an unexpected response while validating the API key."
        )

    return True


def validate_steam_account(steam_id, steam_api_key):
    steam_id = str(steam_id).strip()

    if not steam_id.isdigit():
        return False

    data = _get_steam_json(
        "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
        steam_api_key,
        params={
            "steamids": steam_id,
        },
        timeout=15,
    )

    response = data.get("response")

    if not isinstance(response, dict):
        raise SteamResponseError("Steam returned unexpected account data.")

    players = response.get("players")

    if not isinstance(players, list):
        raise SteamResponseError("Steam returned unexpected account data.")

    return any(
        isinstance(player, dict) and str(player.get("steamid")) == steam_id
        for player in players
    )
