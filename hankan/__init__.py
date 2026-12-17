import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from pathlib import Path

from flask import Flask, abort, g, render_template, request, session
from werkzeug.exceptions import HTTPException

from .core import ROLES, STAFF, Invalid, db, decrypt, one, photos_dir, today


def key_file(path, existing=False):
    if not path.exists():
        if existing:
            raise RuntimeError(
                "기존 데이터의 키를 찾을 수 없습니다. 보관한 키를 복구하세요."
            )
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as f:
            f.write(secrets.token_bytes(32))
    key = path.read_bytes()
    if len(key) != 32:
        raise RuntimeError("키 파일을 확인해 주세요.")
    return key


def create_app(root=None, *, demo=False):
    from . import applications, auth, backup, contracts, departures, payments, unit

    base = Path(
        root
        or os.environ.get(
            "HANKAN_HOME", Path(__file__).resolve().parents[1] / "instance"
        )
    ).resolve()
    storage = base / "data"
    storage.mkdir(parents=True, exist_ok=True, mode=0o700)
    app = Flask(__name__, instance_path=str(storage))
    database = storage / "hankan.sqlite"
    contact = key_file(base / "keys" / "contact.key", database.exists())
    app.config.update(
        DB=database,
        CONTACT_KEY=contact,
        SECRET_KEY=key_file(base / "keys" / "session.key"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_NAME="hankan_demo" if demo else "hankan",
        MAX_CONTENT_LENGTH=52 * 1024 * 1024,
        MAX_FORM_PARTS=65,
        DEMO=demo,
        BACKUPS=base / "backups",
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
    )
    app.config["BACKUPS"].mkdir(exist_ok=True, mode=0o700)
    for module in (auth, unit, applications, contracts, payments, departures, backup):
        app.register_blueprint(module.bp)

    @app.teardown_appcontext
    def close(error):
        if "db" in g:
            g.db.close()

    with app.app_context():
        photos_dir().mkdir(exist_ok=True, mode=0o700)
        db().executescript(Path(app.root_path, "schema.sql").read_text("utf-8"))
        sample = one("SELECT contact FROM users LIMIT 1")
        if sample:
            decrypt(sample["contact"])

    @app.before_request
    def prepare():
        g.user, g.staff, g.new_files = None, False, []
        g.today = today()
        if request.endpoint == "static":
            return
        if request.method == "POST":
            token = session.get("csrf", "")
            if not token or not hmac.compare_digest(
                token.encode(), request.form.get("_csrf", "").encode()
            ):
                abort(400, "화면이 만료됐습니다. 다시 열어 주세요.")
            db().execute("BEGIN IMMEDIATE")
        if session.get("sid"):
            g.digest = hashlib.sha256(session["sid"].encode()).hexdigest()
            g.user = one(
                """SELECT u.* FROM sessions s JOIN users u ON s.user_id=u.id
                WHERE s.digest=? AND s.expires>? AND u.enabled=1""",
                g.digest,
                int(time.time()),
            )
            g.staff = bool(g.user and g.user["role"] in STAFF)
            if not g.user:
                session.clear()

    @app.after_request
    def finish(response):
        if "db" in g and db().in_transaction:
            if 200 <= response.status_code < 400:
                db().commit()
            else:
                db().rollback()
                for path in g.get("new_files", []):
                    path.unlink(missing_ok=True)
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.context_processor
    def context():
        return dict(
            csrf=session.setdefault("csrf", secrets.token_urlsafe(32)),
            roles=ROLES,
            demo=demo,
        )

    @app.errorhandler(Invalid)
    def validation(error):
        return render_template("error.html", message=str(error)), 422

    @app.errorhandler(sqlite3.IntegrityError)
    def conflict(error):
        return render_template(
            "error.html",
            message="중복되거나 처리된 요청입니다. 최신 내역을 확인해 주세요.",
        ), 409

    @app.errorhandler(HTTPException)
    def error_page(error):
        message = {
            400: "요청이 만료되었거나 올바르지 않습니다.",
            401: "로그인 후 이용해 주세요.",
            403: "이 작업은 현재 계정에서 할 수 없습니다.",
            404: "해당 자료를 찾을 수 없습니다.",
            413: "첨부 파일의 크기를 줄여 주세요.",
        }.get(error.code, "요청을 처리하지 못했습니다.")
        return render_template("error.html", message=message), error.code

    app.jinja_env.filters.update(won=lambda n: f"{n:,}원", phone=decrypt)
    return app
