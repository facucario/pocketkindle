import base64
import hashlib
import os
from datetime import datetime, timedelta
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, make_response

from instapaper_client import InstapaperClient, InstapaperCredentials, InstapaperError


load_dotenv()

# Reader font sizes (in em, relative to the browser default). The reader's
# A-/A+ buttons step through this list; the chosen index lives in a cookie so
# the server can render the right size up front and the page never jumps.
FONT_SIZES = [0.8, 0.9, 1.0, 1.1, 1.25, 1.4, 1.6, 1.8, 2.0, 2.3]
DEFAULT_FONT_LEVEL = 2
FONT_COOKIE = "pk_font"

# Other reading settings: each is a cookie holding one of these values. The
# first value is the default. The chosen values become classes on <body>
# (e.g. "rs-family-serif"), which the stylesheet uses.
READING_OPTIONS = {
    "theme": ["light", "dark"],
    "family": ["sans", "serif"],
    "spacing": ["normal", "compact", "relaxed"],
    "margin": ["normal", "narrow", "wide"],
}
COOKIE_MAX_AGE = 60 * 60 * 24 * 365

# Library tabs: Instapaper folder id -> tab label. In Instapaper, finishing an
# article means archiving it, so "Archive" is also where read articles live.
FOLDERS = {"unread": "Unread", "archive": "Archive"}

# How long the "Archived … Undo" banner stays before hiding itself.
UNDO_SECONDS = 10

# Articles sent to the library per request (split into screens in the browser).
LIBRARY_BATCH = 50

# How many unread bookmarks to look through when finding the next article.
NEXT_LOOKUP_LIMIT = 500


def _load_secret_key() -> str:
    """The key that protects sign-ins. There is no fallback on purpose: a
    default in public source code would let anyone forge a session."""
    key = os.environ.get("POCKETKINDLE_SECRET_KEY", "").strip()
    if not key or key == "dev-secret-change-me":
        raise RuntimeError(
            "Set POCKETKINDLE_SECRET_KEY to a long random value, "
            "for example the output of: openssl rand -hex 32"
        )
    return key


def _token_cipher(secret_key: str) -> Fernet:
    """Encrypts the Instapaper tokens kept in the session cookie, which Flask
    signs but doesn't encrypt."""
    digest = hashlib.sha256(b"pocketkindle-token-encryption:" + secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def create_app() -> Flask:
    app = Flask(__name__)

    # Configuration
    app.secret_key = _load_secret_key()
    cipher = _token_cipher(app.secret_key)
    app.permanent_session_lifetime = timedelta(days=7)

    # Basic security-related config for cookies
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Only send the sign-in cookie over HTTPS. Opt out only to run the app
        # over plain HTTP on your own network.
        SESSION_COOKIE_SECURE=os.environ.get("POCKETKINDLE_ALLOW_HTTP") != "1",
    )

    def _get_client() -> InstapaperClient:
        return InstapaperClient.from_env()

    def _get_creds() -> InstapaperCredentials | None:
        token = session.get("instapaper_token")
        secret = session.get("instapaper_token_secret")
        if not token or not secret:
            return None
        try:
            return InstapaperCredentials(
                oauth_token=cipher.decrypt(token).decode(),
                oauth_token_secret=cipher.decrypt(secret).decode(),
            )
        except InvalidToken:
            # Signed in before tokens were encrypted: sign in again.
            session.pop("instapaper_token", None)
            session.pop("instapaper_token_secret", None)
            return None

    def _font_level() -> int:
        try:
            level = int(request.cookies.get(FONT_COOKIE, DEFAULT_FONT_LEVEL))
        except (TypeError, ValueError):
            level = DEFAULT_FONT_LEVEL
        return max(0, min(len(FONT_SIZES) - 1, level))

    def _reading_options() -> dict[str, str]:
        chosen = {}
        for name, values in READING_OPTIONS.items():
            value = request.cookies.get(f"pk_{name}")
            chosen[name] = value if value in values else values[0]
        return chosen

    def _pop_undo():
        # The "Archived … Undo" banner is shown once, on the next page rendered.
        return session.pop("undo", None)

    @app.context_processor
    def _inject_settings():
        level = _font_level()
        options = _reading_options()
        return {
            "font_level": level,
            "font_sizes": FONT_SIZES,
            "font_size_em": FONT_SIZES[level],
            "reading_options": options,
            "reading_classes": " ".join(f"rs-{k}-{v}" for k, v in options.items()),
            "pop_undo": _pop_undo,
            "undo_seconds": UNDO_SECONDS,
        }

    def _parse_progress(value) -> float:
        try:
            progress = float(value)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, progress))

    @app.template_global("read_url")
    def _read_url(b: dict, folder: str = "unread") -> str:
        """Reader link for a bookmark, carrying what the reader page shows."""
        extra = {"f": folder} if folder != "unread" else {}
        return url_for(
            "read",
            bookmark_id=b.get("bookmark_id"),
            title=b.get("title") or "",
            source=b.get("url") or "",
            saved=b.get("time") or "",
            p=b.get("progress") or "",
            pt=b.get("progress_timestamp") or "",
            **extra,
        )

    def _folder_arg(value: str | None) -> str:
        return value if value in FOLDERS else "unread"

    @app.template_global("library_url")
    def _library_url(folder: str = "unread", page: int = 1) -> str:
        args = {}
        if folder != "unread":
            args["folder"] = folder
        if page > 1:
            args["page"] = page
        return url_for("articles", **args)

    @app.template_filter("progress_label")
    def _progress_label(progress) -> str:
        progress = _parse_progress(progress)
        if progress <= 0.005:
            return ""
        if progress >= 0.98:
            return "Finished"
        return f"{round(progress * 100)}% read"

    @app.template_filter("domain")
    def _domain(url: str | None) -> str:
        if not url:
            return ""
        try:
            netloc = urlparse(url).netloc
        except Exception:
            return ""
        return netloc[4:] if netloc.startswith("www.") else netloc

    @app.template_filter("saved_date")
    def _saved_date(ts) -> str:
        try:
            return datetime.fromtimestamp(int(ts)).strftime("%b %d, %Y")
        except (TypeError, ValueError, OverflowError, OSError):
            return ""

    @app.template_filter("excerpt")
    def _excerpt(text: str | None, length: int = 140) -> str:
        text = " ".join((text or "").split())
        if len(text) <= length:
            return text
        return text[:length].rsplit(" ", 1)[0].rstrip(",.;:") + "…"

    def _login_required():
        if _get_creds() is None:
            return redirect(url_for("login"))
        return None

    @app.route("/")
    def index():
        if _get_creds() is not None:
            return redirect(url_for("articles"))
        return redirect(url_for("login"))

    @app.route("/login", methods=["GET"])
    def login():
        return render_template("login.html")

    @app.route("/login", methods=["POST"])
    def login_post():
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter both username and password.")
            return redirect(url_for("login"))

        try:
            client = InstapaperClient.from_env()
            creds: InstapaperCredentials = client.get_access_token(username, password)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("login"))

        session.permanent = True
        session["instapaper_token"] = cipher.encrypt(creds.oauth_token.encode()).decode()
        session["instapaper_token_secret"] = cipher.encrypt(creds.oauth_token_secret.encode()).decode()
        session["instapaper_username"] = username

        return redirect(url_for("articles"))

    @app.route("/articles", methods=["GET"])
    def articles():
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        folder = _folder_arg(request.args.get("folder"))
        try:
            page = int(request.args.get("page", "1"))
        except ValueError:
            page = 1
        if page < 1:
            page = 1
        # The server sends a batch of articles; library.js splits it into
        # screen-sized pages so Newer/Older is always visible without
        # scrolling. "page" here counts batches.
        page_size = LIBRARY_BATCH
        # Fetch one extra item to know if a "More" page exists.
        limit = min((page_size * page) + 1, 500)

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        try:
            data = client.list_bookmarks(creds, folder_id=folder, limit=limit)
        except InstapaperError as exc:
            flash(str(exc))
            data = {"user": None, "bookmarks": []}
            page = 1
            limit = page_size

        bookmarks_all = data.get("bookmarks", [])
        start = (page - 1) * page_size
        end = start + page_size
        bookmarks = bookmarks_all[start:end]
        user = data.get("user")
        has_next = len(bookmarks_all) > end
        has_prev = page > 1
        return render_template(
            "articles.html",
            folder=folder,
            folders=FOLDERS,
            bookmarks=bookmarks,
            user=user,
            page=page,
            has_next=has_next,
            has_prev=has_prev,
        )

    @app.route("/read/<int:bookmark_id>", methods=["GET"])
    def read(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        try:
            html = client.get_text(creds, bookmark_id)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("articles"))

        title = request.args.get("title") or ""
        folder = _folder_arg(request.args.get("f"))
        reading_mode = session.get("reading_mode", "paged")

        raw_source = request.args.get("source") or ""
        raw_saved = request.args.get("saved") or ""

        parts = [p for p in (_domain(raw_source), _saved_date(raw_saved) if raw_saved else "") if p]
        article_meta = " · ".join(parts)

        # Instapaper's saved position, so the reader can resume from it when
        # it is newer than the position saved on this device.
        progress = _parse_progress(request.args.get("p"))
        try:
            progress_ts = int(request.args.get("pt") or 0)
        except ValueError:
            progress_ts = 0

        return render_template(
            "reader.html",
            bookmark_id=bookmark_id,
            article_html=html,
            article_title=title,
            reading_mode=reading_mode,
            article_meta=article_meta,
            progress=progress,
            progress_ts=progress_ts,
            folder=folder,
        )

    @app.route("/read/<int:bookmark_id>/progress", methods=["POST"])
    def save_progress(bookmark_id: int):
        creds = _get_creds()
        if creds is None:
            return "", 401
        progress = _parse_progress(request.form.get("progress"))
        try:
            ts = int(request.form.get("ts") or 0) or None
        except ValueError:
            ts = None
        try:
            _get_client().update_read_progress(creds, bookmark_id, progress, ts)
        except InstapaperError:
            return "", 502
        return "", 204

    def _bookmark_after(creds: InstapaperCredentials, bookmark_id: int) -> dict | None:
        """The unread bookmark listed after this one (or the first, if this
        one is no longer in the list)."""
        data = _get_client().list_bookmarks(creds, folder_id="unread", limit=NEXT_LOOKUP_LIMIT)
        bookmarks = data.get("bookmarks", [])
        for i, b in enumerate(bookmarks):
            if b.get("bookmark_id") == bookmark_id:
                return bookmarks[i + 1] if i + 1 < len(bookmarks) else None
        for b in bookmarks:
            if b.get("bookmark_id") != bookmark_id:
                return b
        return None

    def _go_to_next(next_bookmark: dict | None):
        if next_bookmark is None:
            flash("That was the last unread article.")
            return redirect(url_for("articles"))
        return redirect(_read_url(next_bookmark))

    @app.route("/read/<int:bookmark_id>/next", methods=["GET"])
    def next_article(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect
        creds = _get_creds()
        assert creds is not None
        try:
            next_bookmark = _bookmark_after(creds, bookmark_id)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("articles"))
        return _go_to_next(next_bookmark)

    @app.route("/articles/<int:bookmark_id>/archive", methods=["POST"])
    def archive(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        then = request.form.get("then", "library")

        # Work out the next article before this one leaves the unread list.
        next_bookmark = None
        if then == "next":
            try:
                next_bookmark = _bookmark_after(creds, bookmark_id)
            except InstapaperError:
                next_bookmark = None

        try:
            client.archive(creds, bookmark_id)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("articles"))

        session["undo"] = {
            "bookmark_id": bookmark_id,
            "title": (request.form.get("title") or "")[:120],
        }
        if then == "next":
            return _go_to_next(next_bookmark)
        return redirect(url_for("articles"))

    @app.route("/articles/<int:bookmark_id>/delete", methods=["POST"])
    def delete(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        title = (request.form.get("title") or "")[:120]
        back = _folder_arg(request.form.get("back"))
        try:
            page = max(1, int(request.form.get("page") or 1))
        except ValueError:
            page = 1

        # Deleting can't be undone, so it needs confirming. The Delete buttons
        # ask for a second tap and then send confirm=1; without that (e.g. no
        # JavaScript) show a confirmation page instead.
        if request.form.get("confirm") != "1":
            return render_template(
                "delete_confirm.html",
                bookmark_id=bookmark_id,
                title=title,
                back=back,
                page=page,
            )

        creds = _get_creds()
        assert creds is not None
        try:
            _get_client().delete(creds, bookmark_id)
            flash(f"Deleted “{title}”." if title else "Article deleted.")
        except InstapaperError as exc:
            flash(str(exc))
        return redirect(_library_url(back, page))

    @app.route("/articles/<int:bookmark_id>/unarchive", methods=["POST"])
    def unarchive(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        creds = _get_creds()
        assert creds is not None
        try:
            _get_client().unarchive(creds, bookmark_id)
            flash("Moved back to Unread.")
        except InstapaperError as exc:
            flash(str(exc))
        # From the Archive tab, stay on it (same page); otherwise go to Unread.
        back = _folder_arg(request.form.get("back"))
        try:
            page = max(1, int(request.form.get("page") or 1))
        except ValueError:
            page = 1
        return redirect(_library_url(back, page if back != "unread" else 1))

    @app.route("/logout", methods=["GET"])
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/settings", methods=["GET", "POST"])
    def settings():
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        if request.method == "POST":
            reading_mode = request.form.get("reading_mode", "paged")
            if reading_mode not in ("scroll", "paged"):
                reading_mode = "paged"
            session["reading_mode"] = reading_mode
            try:
                level = int(request.form.get("font_level", DEFAULT_FONT_LEVEL))
            except (TypeError, ValueError):
                level = DEFAULT_FONT_LEVEL
            level = max(0, min(len(FONT_SIZES) - 1, level))
            flash("Settings saved.")
            resp = make_response(redirect(url_for("settings")))
            resp.set_cookie(FONT_COOKIE, str(level), max_age=COOKIE_MAX_AGE, samesite="Lax")
            for name, values in READING_OPTIONS.items():
                value = request.form.get(name)
                if value in values:
                    resp.set_cookie(f"pk_{name}", value, max_age=COOKIE_MAX_AGE, samesite="Lax")
            return resp

        return render_template(
            "settings.html",
            reading_mode=session.get("reading_mode", "paged"),
            reading_choices=READING_OPTIONS,
        )

    return app


if __name__ == "__main__":
    flask_app = create_app()
    flask_app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))

