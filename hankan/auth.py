import hashlib
import re
import secrets
import time

from flask import Blueprint, g, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .core import done, field, insert, now, one, phone, require, roles, write

bp = Blueprint("auth", __name__)


def create_user(login, password, name, contact, role="tenant"):
    require(
        re.fullmatch(r"[a-zA-Z0-9_-]{3,32}", login),
        "아이디는 영문·숫자·밑줄·하이픈으로 3~32자입니다.",
    )
    require(10 <= len(password) <= 128, "비밀번호는 10~128자로 입력해 주세요.")
    require(1 <= len(name.strip()) <= 40, "이름을 확인해 주세요.")
    require(
        not one("SELECT 1 FROM users WHERE login=?", login),
        "이미 사용 중인 아이디입니다.",
    )
    return insert(
        "users",
        dict(
            login=login,
            password=generate_password_hash(password),
            name=name.strip(),
            contact=phone(contact),
            role=role,
            created=now(),
        ),
    )


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "GET":
        return render_template("login.html", title="임차인 가입", signup=True)
    create_user(
        field("login", "아이디"),
        request.form.get("password", ""),
        field("name", "이름", 40),
        field("contact", "연락처"),
    )
    return done("임차인 계정이 만들어졌습니다. 로그인해 주세요.", "/login")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", title="로그인")
    user = one(
        "SELECT * FROM users WHERE login=? AND enabled=1", field("login", "아이디")
    )
    password = request.form.get("password", "")
    require(
        user
        and len(password) <= 128
        and check_password_hash(user["password"], password),
        "아이디와 비밀번호를 확인해 주세요.",
    )
    if g.user:
        write("DELETE FROM sessions WHERE digest=?", g.digest)
    session.clear()
    sid = secrets.token_urlsafe(32)
    session["sid"] = sid
    write("DELETE FROM sessions WHERE expires<=?", int(time.time()))
    insert(
        "sessions",
        dict(
            digest=hashlib.sha256(sid.encode()).hexdigest(),
            user_id=user["id"],
            expires=int(time.time()) + 8 * 3600,
        ),
    )
    return done("로그인했습니다.", "/")


@bp.post("/logout")
@roles()
def logout():
    write("DELETE FROM sessions WHERE digest=?", g.digest)
    session.clear()
    return done("로그아웃했습니다.", "/login")
