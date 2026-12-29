import base64
import hashlib
import hmac
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, make_response

from instapaper_client import (
    InstapaperAuthError,
    InstapaperClient,
    InstapaperCredentials,
    InstapaperError,
)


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
    "bar": ["hidden", "fixed"],
}
COOKIE_MAX_AGE = 60 * 60 * 24 * 365

# Library lists: name used in our URLs -> label. In Instapaper, finishing an
# article means archiving it, so "Archive" is also where read articles live.
# The user's own folders go by their numeric id instead of a name.
LISTS = {"unread": "Unread", "liked": "Liked", "archive": "Archive"}

# The same lists -> Instapaper's name for the section.
SECTIONS = {"unread": "home", "liked": "liked", "archive": "archive"}

# How long the "Archived … Undo" banner stays before hiding itself.
UNDO_SECONDS = 10

# Articles sent to the library per request (split into screens in the browser).
LIBRARY_BATCH = 50

# Reading speed behind "12 min read".
WORDS_PER_MINUTE = 230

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
        if not token:
            return None
        try:
            return InstapaperCredentials(oauth_token=cipher.decrypt(token).decode())
        except InvalidToken:
            # Signed in before tokens were encrypted: sign in again.
            session.pop("instapaper_token", None)
            return None

    @app.errorhandler(InstapaperAuthError)
    def _sign_in_again(_exc):
        session.clear()
        flash("Instapaper signed you out. Please sign in again.")
        return redirect(url_for("login"))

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
            "list_names": LISTS,
            "undo_seconds": UNDO_SECONDS,
        }

    def _parse_progress(value) -> float:
        try:
            progress = float(value)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, progress))

    @app.template_global("bookmark_place")
    def _bookmark_place(b: dict) -> str:
        """Where a bookmark is kept: "unread", "archive" or a folder id. (Liked
        isn't a place: a liked bookmark is also in one of these.)"""
        if b.get("archived"):
            return "archive"
        return str(b.get("folder_id") or "unread")

    @app.template_global("read_url")
    def _read_url(b: dict, folder: str = "unread") -> str:
        """Reader link for a bookmark, carrying what the reader page shows."""
        extra = {"f": folder} if folder != "unread" else {}
        if b.get("liked"):
            extra["l"] = 1
        progress = b.get("progress") or {}
        return url_for(
            "read",
            bookmark_id=b.get("id"),
            title=b.get("title") or "",
            source=b.get("url") or "",
            saved=b.get("time") or "",
            p=progress.get("percentage") or "",
            pt=progress.get("timestamp") or "",
            at=_bookmark_place(b),
            **extra,
        )

    def _folder_arg(value: str | None) -> str:
        """A library list from a request: a LISTS name or a folder id."""
        value = value or ""
        is_folder_id = value.isascii() and value.isdigit()
        return value if value in LISTS or is_folder_id else "unread"

    def _page_arg(value: str | None) -> int:
        try:
            return max(1, int(value or 1))
        except ValueError:
            return 1

    def _list_args(folder: str) -> dict[str, str]:
        """How to ask Instapaper for a library list."""
        if folder in SECTIONS:
            return {"section": SECTIONS[folder]}
        return {"section": "folder", "folder_id": folder}

    @app.template_global("library_url")
    def _library_url(folder: str | int = "unread", page: int = 1) -> str:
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

    def _article_meta(article: dict, source: str, saved: str) -> list[str]:
        """The lines under the article title, leaving out whatever isn't known:
        who wrote it and when, then where it's from and how long it is."""
        metadata = article.get("metadata") or {}
        author = " ".join(((metadata.get("author") or {}).get("name") or "").split())
        if author and not author.lower().startswith("by "):
            author = f"By {author}"
        published = ""
        if metadata.get("pubtime"):
            try:
                # In UTC: a bare publication date is midnight UTC, which local
                # time could turn into the day before.
                published = datetime.fromtimestamp(
                    int(metadata["pubtime"]), timezone.utc
                ).strftime("%b %d, %Y")
            except (TypeError, ValueError, OverflowError, OSError):
                pass

        try:
            words = int(article["content"].get("words") or 0)
        except (TypeError, ValueError):
            words = 0
        length = []
        if words > 0:
            minutes = max(1, round(words / WORDS_PER_MINUTE))
            length = [f"{words:,} word{'' if words == 1 else 's'}", f"{minutes} min read"]

        saved_on = _saved_date(saved)
        lines = [
            [author, published],
            [_domain(source), *length, f"Saved {saved_on}" if saved_on else ""],
        ]
        return [" · ".join(p for p in line if p) for line in lines if any(line)]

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
        return render_template("login.html", use_password=request.args.get("password") == "1")

    def _callback_url() -> str:
        """Where Instapaper sends people back to. It has to match a callback
        URI in the Instapaper app's settings exactly. HTTPS is assumed, since
        sign-in needs it and the app can't see it from behind a proxy."""
        scheme = "https" if app.config["SESSION_COOKIE_SECURE"] else "http"
        return url_for("login_callback", _external=True, _scheme=scheme)

    def _sign_in(creds: InstapaperCredentials, username: str) -> None:
        session.permanent = True
        session["instapaper_token"] = cipher.encrypt(creds.oauth_token.encode()).decode()
        session["instapaper_username"] = username

    @app.route("/login/instapaper", methods=["GET"])
    def login_start():
        """Send the user to Instapaper to approve the app."""
        try:
            client = _get_client()
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("login"))
        # Checked on the way back, so nobody can slip someone else's sign-in
        # into this browser.
        session["login_state"] = secrets.token_urlsafe(32)
        return redirect(client.authorize_url(_callback_url(), session["login_state"]))

    @app.route("/login/callback", methods=["GET"])
    def login_callback():
        """Instapaper sends the user back here with a code, or an error."""
        expected = session.pop("login_state", "")
        state = request.args.get("state", "")
        if not expected or not hmac.compare_digest(expected.encode(), state.encode()):
            flash("That sign-in link has expired. Please try again.")
            return redirect(url_for("login"))
        code = request.args.get("code")
        if not code:
            if request.args.get("error") == "access_denied":
                flash("Sign-in was cancelled.")
            else:
                flash("Instapaper sign-in failed. Please try again.")
            return redirect(url_for("login"))
        try:
            creds, username = _get_client().exchange_code(code, _callback_url())
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("login"))
        _sign_in(creds, username)
        return redirect(url_for("articles"))

    @app.route("/login", methods=["POST"])
    def login_post():
        """The password form: a backup until Instapaper turns it off."""
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter both username and password.")
            return redirect(url_for("login", password=1))

        try:
            client = InstapaperClient.from_env()
            creds = client.get_access_token(username, password)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(url_for("login", password=1))

        _sign_in(creds, username)
        return redirect(url_for("articles"))

    def _folder_title(creds: InstapaperCredentials, folder_id: str) -> str:
        try:
            for f in _get_client().list_folders(creds):
                if str(f.get("id")) == folder_id:
                    return f.get("title") or "Folder"
        except InstapaperError:
            pass  # The articles matter more than the heading.
        return "Folder"

    @app.route("/folders", methods=["GET"])
    def folders():
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect
        creds = _get_creds()
        assert creds is not None
        failed = False
        try:
            all_folders = _get_client().list_folders(creds)
        except InstapaperError as exc:
            flash(str(exc))
            all_folders = []
            failed = True
        return render_template("folders.html", folders=all_folders, failed=failed)

    @app.route("/articles", methods=["GET"])
    def articles():
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        folder = _folder_arg(request.args.get("folder"))
        page = _page_arg(request.args.get("page"))
        # The server sends a batch of articles; library.js splits it into
        # screen-sized pages so Newer/Older is always visible without
        # scrolling. "page" here counts batches.
        creds = _get_creds()
        assert creds is not None
        try:
            data = _get_client().list_bookmarks(
                creds,
                limit=LIBRARY_BATCH,
                offset=(page - 1) * LIBRARY_BATCH,
                **_list_args(folder),
            )
        except InstapaperError as exc:
            flash(str(exc))
            data = {}
            page = 1

        bookmarks = data.get("bookmarks") or []
        total = data.get("total") or 0
        pages = max(1, -(-total // LIBRARY_BATCH))
        if not bookmarks and page > pages:
            # E.g. the only article in the last batch was just archived.
            return redirect(_library_url(folder, pages))
        return render_template(
            "articles.html",
            folder=folder,
            list_name=LISTS.get(folder) or _folder_title(creds, folder),
            bookmarks=bookmarks,
            page=page,
            pages=pages,
            total=total,
            batch_size=LIBRARY_BATCH,
            has_next=page < pages,
            has_prev=page > 1,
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
            # Both at once, so highlights don't make articles slower to open.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending_highlights = pool.submit(client.list_highlights, creds, bookmark_id)
                article = client.get_article(creds, bookmark_id)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(_library_url(_folder_arg(request.args.get("f"))))
        try:
            highlights = [
                {
                    "text": h["text"],
                    "note": h.get("note") or "",
                    "position": h.get("position") or 0,
                }
                for h in pending_highlights.result()
                if h.get("text")
            ]
        except InstapaperError as exc:
            # The article is still worth reading without them.
            flash(str(exc))
            highlights = []

        title = request.args.get("title") or (article.get("metadata") or {}).get("title") or ""
        folder = _folder_arg(request.args.get("f"))
        at = _folder_arg(request.args.get("at") or folder)
        reading_mode = session.get("reading_mode", "paged")

        article_meta = _article_meta(
            article,
            source=request.args.get("source") or "",
            saved=request.args.get("saved") or "",
        )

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
            article_html=article["content"]["body"],
            article_title=title,
            reading_mode=reading_mode,
            article_meta=article_meta,
            highlights=highlights,
            progress=progress,
            progress_ts=progress_ts,
            folder=folder,
            at=at,
            archived=at == "archive",
            liked=request.args.get("l") == "1",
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
        except InstapaperAuthError:
            return "", 401
        except InstapaperError:
            return "", 502
        return "", 204

    def _bookmark_after(creds: InstapaperCredentials, bookmark_id: int, folder: str) -> dict | None:
        """The bookmark listed after this one in a library list (or the first,
        if this one is no longer in it)."""
        data = _get_client().list_bookmarks(creds, limit=NEXT_LOOKUP_LIMIT, **_list_args(folder))
        bookmarks = data.get("bookmarks") or []
        for i, b in enumerate(bookmarks):
            if b.get("id") == bookmark_id:
                return bookmarks[i + 1] if i + 1 < len(bookmarks) else None
        return bookmarks[0] if bookmarks else None

    def _go_to_next(next_bookmark: dict | None, folder: str):
        if next_bookmark is None:
            flash("That was the last unread article." if folder == "unread"
                  else "That was the last article in this list.")
            return redirect(_library_url(folder))
        return redirect(_read_url(next_bookmark, folder))

    @app.route("/read/<int:bookmark_id>/next", methods=["GET"])
    def next_article(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect
        creds = _get_creds()
        assert creds is not None
        folder = _folder_arg(request.args.get("f"))
        try:
            next_bookmark = _bookmark_after(creds, bookmark_id, folder)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(_library_url(folder))
        return _go_to_next(next_bookmark, folder)

    @app.route("/articles/<int:bookmark_id>/archive", methods=["POST"])
    def archive(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        then = request.form.get("then", "library")
        # The list it was archived from, and where the article was kept (they
        # differ in Liked), so Undo can put it back.
        back = _folder_arg(request.form.get("back"))
        at = _folder_arg(request.form.get("at"))
        library = _library_url(back, _page_arg(request.form.get("page")))

        # Work out the next article before this one leaves the list.
        next_bookmark = None
        if then == "next":
            try:
                next_bookmark = _bookmark_after(creds, bookmark_id, back)
            except InstapaperError:
                next_bookmark = None

        try:
            client.move(creds, bookmark_id, "archive", "Failed to archive the article.")
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(library)

        session["undo"] = {
            "bookmark_id": bookmark_id,
            "title": (request.form.get("title") or "")[:120],
            "at": at,
            "back": back,
        }
        if then == "next":
            return _go_to_next(next_bookmark, back)
        return redirect(library)

    @app.route("/articles/<int:bookmark_id>/like", methods=["POST"])
    def like(bookmark_id: int):
        """Like or unlike. The reader sends ajax=1 and gets a bare status."""
        ajax = request.form.get("ajax") == "1"
        creds = _get_creds()
        if creds is None:
            return ("", 401) if ajax else redirect(url_for("login"))
        liked = request.form.get("liked") == "1"
        try:
            _get_client().set_liked(creds, bookmark_id, liked)
        except InstapaperAuthError:
            if ajax:
                return "", 401
            raise
        except InstapaperError as exc:
            if ajax:
                return "", 502
            flash(str(exc))
        else:
            if ajax:
                return "", 204
            title = (request.form.get("title") or "")[:120]
            article = f"“{title}”" if title else "the article"
            flash(f"Liked {article}." if liked else f"Removed {article} from Liked.")
        back = _folder_arg(request.form.get("back"))
        return redirect(_library_url(back, _page_arg(request.form.get("page"))))

    @app.route("/articles/<int:bookmark_id>/move", methods=["GET", "POST"])
    def move(bookmark_id: int):
        """Choose a folder for an article (GET), then move it there (POST)."""
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect
        creds = _get_creds()
        assert creds is not None

        back = _folder_arg(request.values.get("back"))
        page = _page_arg(request.values.get("page"))
        library = _library_url(back, page)
        try:
            if request.method == "POST":
                to = _folder_arg(request.form.get("to"))
                name = (request.form.get("name") or "")[:120] or "folder"
                _get_client().move(creds, bookmark_id, SECTIONS.get(to, to))
                flash(f"Moved to {name}.")
                return redirect(library)
            all_folders = _get_client().list_folders(creds)
        except InstapaperError as exc:
            flash(str(exc))
            return redirect(library)

        return render_template(
            "move.html",
            bookmark_id=bookmark_id,
            title=(request.args.get("title") or "")[:200],
            at=_folder_arg(request.args.get("at")),
            back=back,
            page=page,
            places=[("unread", "Unread")]
            + [(str(f.get("id")), f.get("title") or "Folder") for f in all_folders],
        )

    @app.route("/articles/<int:bookmark_id>/delete", methods=["POST"])
    def delete(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        title = (request.form.get("title") or "")[:120]
        back = _folder_arg(request.form.get("back"))
        page = _page_arg(request.form.get("page"))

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
        # Undo says where the article was; otherwise it goes to Unread.
        to = _folder_arg(request.form.get("to"))
        try:
            _get_client().move(
                creds, bookmark_id, SECTIONS.get(to, to), "Failed to move the article back."
            )
            flash(f"Moved back to {LISTS.get(to, 'its folder')}.")
        except InstapaperError as exc:
            flash(str(exc))
        # Stay on the list this came from (same page).
        back = _folder_arg(request.form.get("back"))
        page = _page_arg(request.form.get("page"))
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

