import re
from dataclasses import dataclass
from pathlib import Path

from local_steam import find_steam_directory

TOKEN_RE = re.compile(r'"((?:\\.|[^"\\])*)"|([{}])')
FULLY_INSTALLED_FLAG = 4


@dataclass(frozen=True)
class LocalInstallScanResult:
    installed: dict[int, dict]
    unknown_app_ids: set[int]
    complete: bool


def _decode_vdf_string(value):
    return value.replace(r"\\", "\\").replace(r"\"", '"')


def _parse_vdf(text):
    tokens = []

    for match in TOKEN_RE.finditer(text):
        quoted, brace = match.groups()
        tokens.append(brace if brace is not None else _decode_vdf_string(quoted))

    def parse_object(index, stop_at_brace):
        result = {}

        while index < len(tokens):
            token = tokens[index]

            if token == "}":
                if not stop_at_brace:
                    raise ValueError("Unexpected closing brace in VDF data.")

                return result, index + 1

            if token == "{":
                raise ValueError("Unexpected opening brace in VDF data.")

            key = token
            index += 1

            if index >= len(tokens):
                raise ValueError("VDF key has no value.")

            token = tokens[index]

            if token == "{":
                value, index = parse_object(index + 1, True)
            elif token == "}":
                raise ValueError("VDF key has no value before closing brace.")
            else:
                value = token
                index += 1

            result[key] = value

        if stop_at_brace:
            raise ValueError("VDF object is missing a closing brace.")

        return result, index

    parsed, _index = parse_object(0, False)
    return parsed


def _read_vdf(path):
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None

    try:
        return _parse_vdf(text)
    except ValueError:
        return None


def _get_casefold(mapping, key, default=None):
    if not isinstance(mapping, dict):
        return default

    target = key.casefold()

    for current_key, value in mapping.items():
        if current_key.casefold() == target:
            return value

    return default


def _app_ids_from_mapping(mapping):
    app_ids = set()

    if not isinstance(mapping, dict):
        return app_ids

    for key in mapping:
        try:
            app_ids.add(int(key))
        except (TypeError, ValueError):
            continue

    return app_ids


def _library_location_text(library_path):
    drive = library_path.drive

    if drive:
        return drive

    anchor = library_path.anchor.rstrip("\\/")

    if anchor:
        return anchor

    return str(library_path)


def _steam_library_entries(steam_dir):
    steam_dir = Path(steam_dir)
    library_file = steam_dir / "steamapps" / "libraryfolders.vdf"
    data = _read_vdf(library_file)

    if data is None:
        return [(steam_dir, set())], False

    folders = _get_casefold(data, "libraryfolders")

    if not isinstance(folders, dict):
        return [(steam_dir, set())], False

    entries = []

    for value in folders.values():
        if not isinstance(value, dict):
            continue

        raw_path = _get_casefold(value, "path")

        if not isinstance(raw_path, str) or not raw_path.strip():
            continue

        apps = _get_casefold(value, "apps", {})
        entries.append(
            (
                Path(raw_path),
                _app_ids_from_mapping(apps),
            )
        )

    if not entries:
        return [(steam_dir, set())], False

    return entries, True


def _parse_appmanifest(path, library_path):
    data = _read_vdf(path)

    if data is None:
        return None

    app_state = _get_casefold(data, "AppState")

    if not isinstance(app_state, dict):
        return None

    raw_app_id = _get_casefold(app_state, "appid")

    try:
        app_id = int(raw_app_id or path.stem.removeprefix("appmanifest_"))
    except (TypeError, ValueError):
        return None

    try:
        state_flags = int(_get_casefold(app_state, "StateFlags", "0"))
    except (TypeError, ValueError):
        state_flags = 0

    if state_flags & FULLY_INSTALLED_FLAG == 0:
        return None

    installdir = _get_casefold(app_state, "installdir", "")
    installdir = installdir.strip() if isinstance(installdir, str) else ""

    try:
        size_bytes = max(
            int(_get_casefold(app_state, "SizeOnDisk", "0")),
            0,
        )
    except (TypeError, ValueError):
        size_bytes = 0

    install_path = None

    if installdir:
        install_path = library_path / "steamapps" / "common" / installdir

    return app_id, {
        "size_bytes": size_bytes,
        "install_path": (
            str(install_path)
            if install_path is not None
            else None
        ),
        "library_path": str(library_path),
        "drive": _library_location_text(library_path),
    }


def scan_installed_apps(steam_dir=None):
    if steam_dir is None:
        steam_dir = find_steam_directory()

    if steam_dir is None:
        return None

    entries, library_list_complete = _steam_library_entries(steam_dir)

    installed = {}
    unknown_app_ids = set()
    scan_complete = library_list_complete
    seen_paths = set()

    for library_path, configured_app_ids in entries:
        path_key = str(library_path).rstrip("\\/").casefold()

        if path_key in seen_paths:
            continue

        seen_paths.add(path_key)

        steamapps = library_path / "steamapps"

        try:
            available = steamapps.is_dir()
        except OSError:
            available = False

        if not available:
            unknown_app_ids.update(configured_app_ids)

            if not configured_app_ids:
                scan_complete = False

            continue

        try:
            manifests = list(steamapps.glob("appmanifest_*.acf"))
        except OSError:
            unknown_app_ids.update(configured_app_ids)

            if not configured_app_ids:
                scan_complete = False

            continue

        parsed_app_ids = set()

        for manifest in manifests:
            parsed = _parse_appmanifest(
                manifest,
                library_path,
            )

            if parsed is None:
                continue

            app_id, state = parsed

            parsed_app_ids.add(app_id)
            installed[app_id] = state

        unknown_app_ids.update(
            configured_app_ids - parsed_app_ids
        )

    return LocalInstallScanResult(
        installed=installed,
        unknown_app_ids=unknown_app_ids,
        complete=scan_complete,
    )


def apply_local_install_state(games, scan_result):
    if scan_result is None:
        for game in games:
            game.installed = None
            game.installed_size_bytes = None
            game.install_path = None
            game.install_drive = None
            game.steam_library_path = None

        return

    for game in games:
        state = scan_result.installed.get(game.app_id)

        if state is not None:
            game.installed = True
            game.installed_size_bytes = state.get("size_bytes")
            game.install_path = state.get("install_path")
            game.install_drive = state.get("drive")
            game.steam_library_path = state.get("library_path")
            continue

        if (
            game.app_id in scan_result.unknown_app_ids
            or not scan_result.complete
        ):
            game.installed = None
        else:
            game.installed = False

        game.installed_size_bytes = None
        game.install_path = None
        game.install_drive = None
        game.steam_library_path = None