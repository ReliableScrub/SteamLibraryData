import threading
import time
from typing import ClassVar

import requests
from howlongtobeatpy import HowLongToBeat, SearchModifiers
from howlongtobeatpy.HTMLRequests import HTMLRequests

HLTB_CONNECT_TIMEOUT = 10
HLTB_READ_TIMEOUT = 20


class HLTBClientCancelled(Exception):
    pass


def _raise_if_cancelled(cancel_requested):
    if cancel_requested is not None and cancel_requested():
        raise HLTBClientCancelled()


class HLTBClientUnavailable(RuntimeError):
    """The HLTB service or its search authentication is unavailable."""


class HLTBClient:
    AUTH_REFRESH_STATUS_CODES: ClassVar[set[int]] = {
        400,
        401,
        403,
        404,
    }

    def __init__(self):
        self._session = HTMLRequests._get_session()
        self._parser = HowLongToBeat(0.0)

        self._user_agent = None
        self._search_url = None
        self._auth_struct = None
        self._auth_initialized = False

        # Search requests are deliberately serialized. HLTB was less reliable
        # when multiple searches were sent concurrently during bulk updates.
        self._request_lock = threading.Lock()
        self._stats_lock = threading.Lock()

        self._stats = {
            "auth_refreshes": 0,
            "auth_refresh_seconds": 0.0,
            "search_posts": 0,
            "search_post_seconds": 0.0,
            "auth_retries": 0,
            "request_failures": 0,
        }

    def reset_stats(self):
        with self._stats_lock:
            for key in self._stats:
                if key.endswith("_seconds"):
                    self._stats[key] = 0.0
                else:
                    self._stats[key] = 0

    def get_stats(self):
        with self._stats_lock:
            return self._stats.copy()

    def reset(self):
        with self._request_lock:
            self._session.close()
            HTMLRequests.CACHED_REQUEST_SESSION = None
            HTMLRequests._clear_cached_search_info()
            self._session = HTMLRequests._get_session()

            self._user_agent = None
            self._search_url = None
            self._auth_struct = None
            self._auth_initialized = False

        self.reset_stats()

    def _increment_stat(
        self,
        key,
        amount=1,
    ):
        with self._stats_lock:
            self._stats[key] += amount

    def _add_seconds(
        self,
        key,
        seconds,
    ):
        with self._stats_lock:
            self._stats[key] += seconds

    def _get_user_agent(self):
        # 1.0.25 uses one identifiable user agent for its session and auth requests.
        # Randomized agents no longer match the upstream transport's behavior.
        if self._user_agent is None:
            self._user_agent = HTMLRequests.USER_AGENT
        return self._user_agent

    def _refresh_auth(self, cancel_requested=None):
        _raise_if_cancelled(cancel_requested)

        refresh_start = time.perf_counter()
        self._increment_stat("auth_refreshes")
        user_agent = self._get_user_agent()

        try:
            search_info = HTMLRequests.send_website_request_getcode(user_agent)
            _raise_if_cancelled(cancel_requested)

            search_path = None

            if search_info is not None and search_info.search_url is not None:
                search_path = search_info.search_url

            auth_struct = HTMLRequests.send_website_get_auth_token(
                search_path,
                user_agent,
            )
            _raise_if_cancelled(cancel_requested)

        except HLTBClientCancelled:
            raise

        except (requests.RequestException, ValueError, TypeError) as error:
            self._increment_stat("request_failures")
            self._auth_struct = None
            self._auth_initialized = False
            if "JSONDecodeError" in type(error).__name__:
                reason = (
                    "HLTB returned a non-JSON authentication response "
                    "(possibly a browser challenge)."
                )
            else:
                reason = f"HLTB authentication request failed: {type(error).__name__}: {error}"
            print(reason)
            raise HLTBClientUnavailable(reason) from error

        finally:
            refresh_seconds = time.perf_counter() - refresh_start
            self._add_seconds(
                "auth_refresh_seconds",
                refresh_seconds,
            )

        if auth_struct is None or not getattr(auth_struct, "auth_token", None):
            self._increment_stat("request_failures")
            self._auth_struct = None
            self._auth_initialized = False
            raise HLTBClientUnavailable(
                "HLTB did not supply an authentication token. "
                "The website may be temporarily unavailable or challenging automated access."
            )

        if search_path is not None:
            self._search_url = HTMLRequests.BASE_URL + search_path
        else:
            self._search_url = HTMLRequests.SEARCH_URL

        self._auth_struct = auth_struct
        self._auth_initialized = True
        return True

    def _post_search(
        self,
        game_name,
        search_modifiers,
        page,
        cancel_requested=None,
    ):
        _raise_if_cancelled(cancel_requested)
        user_agent = self._get_user_agent()

        headers = HTMLRequests._get_search_request_headers(
            self._auth_struct,
            user_agent,
        )

        payload = HTMLRequests._get_search_request_data(
            game_name,
            search_modifiers,
            page,
            self._auth_struct,
        )

        post_start = time.perf_counter()
        self._increment_stat("search_posts")

        try:
            response = self._session.post(
                self._search_url,
                headers=headers,
                data=payload,
                timeout=(HLTB_CONNECT_TIMEOUT, HLTB_READ_TIMEOUT),
            )
            _raise_if_cancelled(cancel_requested)

        except HLTBClientCancelled:
            raise

        except requests.RequestException as error:
            print(f"HLTB transport exception for {game_name}: {error}")
            self._increment_stat("request_failures")
            return None

        finally:
            post_seconds = time.perf_counter() - post_start
            self._add_seconds(
                "search_post_seconds",
                post_seconds,
            )

        return response

    def _parse_results(
        self,
        game_name,
        response_text,
        similarity_case_sensitive,
    ):
        if "<html" in response_text[:1000].lower() or "<title>client challenge" in response_text[:1000].lower():
            self._increment_stat("request_failures")
            raise HLTBClientUnavailable(
                "HLTB search returned an HTML page instead of JSON "
                "(possibly a browser challenge)."
            )
        try:
            return self._parser._HowLongToBeat__parse_web_result(
                game_name,
                response_text,
                input_similarity_case_sensitive=similarity_case_sensitive,
            )
        except (ValueError, TypeError) as error:
            self._increment_stat("request_failures")
            raise HLTBClientUnavailable(
                "HLTB search returned an unreadable response "
                "(possibly an HTML browser challenge instead of JSON)."
            ) from error

    def search(
        self,
        game_name,
        search_modifiers=SearchModifiers.NONE,
        similarity_case_sensitive=True,
        page=1,
        cancel_requested=None,
    ):
        if game_name is None or len(game_name) == 0:
            return None

        while True:
            _raise_if_cancelled(cancel_requested)

            if self._request_lock.acquire(timeout=0.1):
                break

        try:
            _raise_if_cancelled(cancel_requested)

            if not self._auth_initialized and not self._refresh_auth(cancel_requested):
                return None

            response = self._post_search(
                game_name,
                search_modifiers,
                page,
                cancel_requested=cancel_requested,
            )

            if response is None:
                return None

            if response.status_code == 200:
                return self._parse_results(
                    game_name,
                    response.text,
                    similarity_case_sensitive,
                )

            if response.status_code == 429:
                print(f"HLTB rate limited: {game_name}")
                self._increment_stat("request_failures")
                return None

            if response.status_code not in self.AUTH_REFRESH_STATUS_CODES:
                print(
                    f"HLTB transport response: {response.status_code} for {game_name}"
                )
                self._increment_stat("request_failures")
                return None

            # The cached search URL/auth may have expired or changed. Refresh
            # both once, then retry the same search. Higher-level retry logic
            # still handles transient server/network failures.
            self._increment_stat("auth_retries")
            self._auth_initialized = False

            _raise_if_cancelled(cancel_requested)

            if not self._refresh_auth(cancel_requested):
                return None

            response = self._post_search(
                game_name,
                search_modifiers,
                page,
                cancel_requested=cancel_requested,
            )

            if response is None:
                return None

            if response.status_code == 200:
                return self._parse_results(
                    game_name,
                    response.text,
                    similarity_case_sensitive,
                )

            if response.status_code == 429:
                print(f"HLTB rate limited after auth refresh: {game_name}")
            else:
                print(
                    f"HLTB transport response after auth refresh: "
                    f"{response.status_code} "
                    f"for {game_name}"
                )

            self._increment_stat("request_failures")
            return None

        finally:
            self._request_lock.release()


HLTB_CLIENT = HLTBClient()
