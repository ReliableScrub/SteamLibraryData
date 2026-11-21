import shutil
from pathlib import Path

import requests

from api.steam_api import get_game_image_url
from api.store_api import get_header_image_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent
IMAGE_CACHE = PROJECT_ROOT / "data" / "images"


def get_cached_image_path(app_id):
    return IMAGE_CACHE / f"{app_id}.jpg"


def _download_image(url):
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.content


def get_game_image(app_id):
    IMAGE_CACHE.mkdir(parents=True, exist_ok=True)

    image_path = get_cached_image_path(app_id)

    if image_path.exists():
        return image_path

    image_url = get_game_image_url(app_id)

    try:
        image_bytes = _download_image(image_url)
    except requests.HTTPError as error:
        response = error.response

        if response is None or response.status_code != 404:
            raise

        fallback_url = get_header_image_url(app_id)

        if not fallback_url or fallback_url == image_url:
            raise

        image_bytes = _download_image(fallback_url)

    image_path.write_bytes(image_bytes)
    return image_path


def clear_image_cache():
    if IMAGE_CACHE.exists():
        shutil.rmtree(IMAGE_CACHE)
