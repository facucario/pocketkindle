import os
import time
from dataclasses import dataclass
from typing import Any, Dict
from urllib.parse import urlencode

import requests
from requests_oauthlib import OAuth1


API_BASE = "https://www.instapaper.com/api/2"
AUTHORIZE_URL = "https://www.instapaper.com/oauth2/authorize"
TOKEN_URL = "https://www.instapaper.com/oauth2/token"

# API v1's username/password sign-in, kept as a backup. API v2 accepts the
# tokens it hands out. Instapaper turns it off on September 30, 2027.
PASSWORD_LOGIN_URL = "https://www.instapaper.com/api/1/oauth/access_token"

TIMEOUT_SECONDS = 30


class InstapaperError(Exception):
    pass


class InstapaperAuthError(Exception):
    """Instapaper no longer accepts the token: the user must sign in again.

    Deliberately not an InstapaperError, so it isn't shown as an ordinary
    failure; the app handles it in one place.
    """


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise InstapaperError(f"Missing required environment variable: {name}")
    return value


def _parse_qline(line: str) -> Dict[str, str]:
    parts = line.strip().split("&")
    result: Dict[str, str] = {}
    for pair in parts:
        if "=" in pair:
            k, v = pair.split("=", 1)
            result[k] = requests.utils.unquote(v)
    return result


@dataclass
class InstapaperCredentials:
    oauth_token: str


class InstapaperClient:
    def __init__(self, consumer_key: str, consumer_secret: str):
        self.consumer_key = consumer_key
        self.consumer_secret = consumer_secret

    @classmethod
    def from_env(cls) -> "InstapaperClient":
        key = _require_env("INSTAPAPER_CONSUMER_KEY")
        secret = _require_env("INSTAPAPER_CONSUMER_SECRET")
        return cls(key, secret)

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        """Instapaper's page where the user signs in and approves the app."""
        query = urlencode({
            "client_id": self.consumer_key,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
        })
        return f"{AUTHORIZE_URL}?{query}"

    def exchange_code(self, code: str, redirect_uri: str) -> tuple[InstapaperCredentials, str]:
        """Swap the code from the approval page for a token. Returns the
        credentials and the username."""
        failure = "Instapaper sign-in failed. Please try again."
        try:
            resp = requests.post(
                TOKEN_URL,
                data={
                    "client_id": self.consumer_key,
                    "client_secret": self.consumer_secret,
                    "redirect_uri": redirect_uri,
                    "code": code,
                },
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise InstapaperError("Couldn't reach Instapaper. Try again in a moment.") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise InstapaperError(failure) from exc
        if not resp.ok or not isinstance(data, dict) or not data.get("access_token"):
            raise InstapaperError(failure)
        username = (data.get("user") or {}).get("username") or ""
        return InstapaperCredentials(oauth_token=data["access_token"]), username

    def get_access_token(self, username: str, password: str) -> InstapaperCredentials:
        data = {
            "x_auth_mode": "client_auth",
            "x_auth_username": username,
            "x_auth_password": password,
        }
        auth = OAuth1(
            self.consumer_key,
            client_secret=self.consumer_secret,
            signature_method="HMAC-SHA1",
        )
        try:
            resp = requests.post(PASSWORD_LOGIN_URL, data=data, auth=auth, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            raise InstapaperError("Couldn't reach Instapaper. Try again in a moment.") from exc
        if resp.status_code != 200:
            raise InstapaperError("Instapaper login failed.")
        token = _parse_qline(resp.text).get("oauth_token")
        if not token:
            raise InstapaperError("Invalid response from Instapaper when obtaining token.")
        return InstapaperCredentials(oauth_token=token)

    def _call(
        self,
        creds: InstapaperCredentials,
        method: str,
        path: str,
        failure: str,
        params: Dict[str, Any] | None = None,
        body: Dict[str, Any] | None = None,
    ) -> requests.Response:
        """Make an API v2 request. `failure` is the message shown to the user
        if it doesn't work."""
        try:
            resp = requests.request(
                method,
                f"{API_BASE}{path}",
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {creds.oauth_token}"},
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            raise InstapaperError(f"{failure} Couldn't reach Instapaper.") from exc
        if resp.ok:
            return resp
        if resp.status_code == 401:
            raise InstapaperAuthError()
        if resp.status_code == 429:
            raise InstapaperError(f"{failure} Too many requests; try again in a moment.")
        if resp.status_code in (402, 403):
            # Not allowed or out of quota: Instapaper's message says which.
            try:
                failure = f"{failure} Instapaper says: {resp.json()['error']['message']}"
            except (ValueError, KeyError, TypeError):
                pass
        raise InstapaperError(failure)

    def _call_json(self, creds, method, path, failure, **kwargs) -> Dict[str, Any]:
        resp = self._call(creds, method, path, failure, **kwargs)
        try:
            data = resp.json()
        except ValueError as exc:
            raise InstapaperError(failure) from exc
        if not isinstance(data, dict):
            raise InstapaperError(failure)
        return data

    def list_bookmarks(
        self,
        creds: InstapaperCredentials,
        section: str = "home",
        limit: int = 25,
        offset: int = 0,
        folder_id: str | None = None,
    ) -> Dict[str, Any]:
        """One page of a section: {"bookmarks": [...], "total": <section size>}.
        folder_id goes with section="folder"."""
        return self._call_json(
            creds, "GET", "/bookmarks", "Failed to fetch bookmarks from Instapaper.",
            params={"section": section, "limit": limit, "offset": offset, "folder_id": folder_id},
        )

    def get_article(self, creds: InstapaperCredentials, bookmark_id: int) -> Dict[str, Any]:
        """The parsed article: {"metadata": {...}, "content": {"body": ...}}."""
        failure = "Instapaper couldn't get readable text for this article."
        article = self._call_json(creds, "GET", f"/bookmarks/{bookmark_id}/parse", failure)
        if not (article.get("content") or {}).get("body"):
            raise InstapaperError(failure)
        return article

    def list_highlights(self, creds: InstapaperCredentials, bookmark_id: int) -> list[Dict[str, Any]]:
        """Passages the user highlighted in an article, with their notes."""
        data = self._call_json(
            creds, "GET", f"/bookmarks/{bookmark_id}/highlights", "Failed to fetch your highlights.",
        )
        return data.get("highlights") or []

    def update_read_progress(
        self,
        creds: InstapaperCredentials,
        bookmark_id: int,
        progress: float,
        progress_timestamp: int | None = None,
    ) -> None:
        self._call(
            creds, "POST", f"/bookmarks/{bookmark_id}", "Failed to update read progress.",
            body={"progress": {
                "percentage": progress,
                "timestamp": progress_timestamp or int(time.time()),
            }},
        )

    def list_folders(self, creds: InstapaperCredentials) -> list[Dict[str, Any]]:
        """The user's folders, in their own order."""
        data = self._call_json(creds, "GET", "/folders", "Failed to fetch your folders.")
        return data.get("folders") or []

    def move(
        self,
        creds: InstapaperCredentials,
        bookmark_id: int,
        section: str,
        failure: str = "Failed to move the article.",
    ) -> None:
        """Move a bookmark to "home", "archive" or a folder id."""
        self._call(
            creds, "POST", f"/bookmarks/{bookmark_id}/move", failure,
            body={"section": section},
        )

    def set_liked(self, creds: InstapaperCredentials, bookmark_id: int, liked: bool) -> None:
        self._call(
            creds, "POST" if liked else "DELETE", f"/bookmarks/{bookmark_id}/like",
            "Failed to like the article." if liked else "Failed to unlike the article.",
        )

    def delete(self, creds: InstapaperCredentials, bookmark_id: int) -> None:
        """Permanently delete a bookmark from the user's Instapaper account."""
        self._call(creds, "DELETE", f"/bookmarks/{bookmark_id}", "Failed to delete the article.")
