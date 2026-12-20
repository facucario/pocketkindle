import os
from datetime import datetime, timedelta
from urllib.parse import urlparse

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

def create_app() -> Flask:
    app = Flask(__name__)

    # Configuration
    app.secret_key = os.environ.get("POCKETKINDLE_SECRET_KEY", "dev-secret-change-me")
    app.permanent_session_lifetime = timedelta(days=7)

    # Basic security-related config for cookies
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )

    def _get_client() -> InstapaperClient:
        return InstapaperClient.from_env()

    def _get_creds() -> InstapaperCredentials | None:
        token = session.get("instapaper_token")
        secret = session.get("instapaper_token_secret")
        if not token or not secret:
            return None
        return InstapaperCredentials(oauth_token=token, oauth_token_secret=secret)

    def _font_level() -> int:
        try:
            level = int(request.cookies.get(FONT_COOKIE, DEFAULT_FONT_LEVEL))
        except (TypeError, ValueError):
            level = DEFAULT_FONT_LEVEL
        return max(0, min(len(FONT_SIZES) - 1, level))

    @app.context_processor
    def _inject_font():
        level = _font_level()
        return {
            "font_level": level,
            "font_sizes": FONT_SIZES,
            "font_size_em": FONT_SIZES[level],
        }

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
        if "instapaper_token" in session:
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
        session["instapaper_token"] = creds.oauth_token
        session["instapaper_token_secret"] = creds.oauth_token_secret
        session["instapaper_username"] = username

        return redirect(url_for("articles"))

    @app.route("/articles", methods=["GET"])
    def articles():
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        try:
            page = int(request.args.get("page", "1"))
        except ValueError:
            page = 1
        if page < 1:
            page = 1
        page_size = 10
        # Fetch one extra item to know if a "More" page exists.
        limit = min((page_size * page) + 1, 500)

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        try:
            data = client.list_bookmarks(creds, folder_id="unread", limit=limit)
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
        reading_mode = session.get("reading_mode", "paged")

        raw_source = request.args.get("source") or ""
        raw_saved = request.args.get("saved") or ""

        parts = [p for p in (_domain(raw_source), _saved_date(raw_saved) if raw_saved else "") if p]
        article_meta = " · ".join(parts)

        return render_template(
            "reader.html",
            bookmark_id=bookmark_id,
            article_html=html,
            article_title=title,
            reading_mode=reading_mode,
            article_meta=article_meta,
            request_source=raw_source,
            request_saved=raw_saved,
        )

    @app.route("/articles/<int:bookmark_id>/archive", methods=["POST"])
    def archive(bookmark_id: int):
        maybe_redirect = _login_required()
        if maybe_redirect is not None:
            return maybe_redirect

        creds = _get_creds()
        assert creds is not None
        client = _get_client()
        try:
            client.archive(creds, bookmark_id)
        except InstapaperError as exc:
            flash(str(exc))

        return redirect(url_for("articles"))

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
            resp.set_cookie(FONT_COOKIE, str(level), max_age=60 * 60 * 24 * 365, samesite="Lax")
            return resp

        return render_template(
            "settings.html",
            reading_mode=session.get("reading_mode", "paged"),
        )

    return app


if __name__ == "__main__":
    flask_app = create_app()
    flask_app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))

