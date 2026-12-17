"""공통 저장소, 입력 검사와 요청 단위 권한 검사."""

import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import abort, current_app, flash, g, redirect, request

KST = timezone(timedelta(hours=9))
STAFF = ("owner", "family")
ROLES = {"owner": "임대인", "family": "가족 관리자", "tenant": "임차인"}
OPEN = "('검토 중','면담 예정','승인')"


def now():
    return datetime.now(KST).isoformat(" ", timespec="seconds")[:19]


def today():
    return now()[:10]


def db():
    if "db" not in g:
        conn = sqlite3.connect(
            current_app.config["DB"], timeout=15, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        g.db = conn
    return g.db


def one(sql, *args):
    return db().execute(sql, args).fetchone()


def rows(sql, *args):
    return db().execute(sql, args).fetchall()


def write(sql, *args):
    return db().execute(sql, args).lastrowid


def insert(table, data):
    # 표와 열 이름은 서버에서 정한 상수만 받는다.
    fields = ",".join(data)
    marks = ",".join("?" for _ in data)
    return write(f"INSERT INTO {table} ({fields}) VALUES ({marks})", *data.values())


def update(table, key, data):
    fields = ",".join(k + "=?" for k in data)
    write(f"UPDATE {table} SET {fields} WHERE id=?", *data.values(), key)


def photos_dir():
    return Path(current_app.instance_path) / "photos"


def encrypt(text):
    nonce = os.urandom(12)
    return nonce + AESGCM(current_app.config["CONTACT_KEY"]).encrypt(
        nonce, text.encode(), b"hankan/phone"
    )


def decrypt(data):
    return (
        AESGCM(current_app.config["CONTACT_KEY"])
        .decrypt(data[:12], data[12:], b"hankan/phone")
        .decode()
    )


class Invalid(Exception):
    pass


def require(
    ok, message="화면의 정보가 바뀌었습니다. 최신 내용을 확인하고 다시 시도해 주세요."
):
    if not ok:
        raise Invalid(message)


def field(key, label, length=120):
    value = request.form.get(key, "").strip()
    require(
        0 < len(value) <= length and "\0" not in value,
        f"{label} 항목을 1~{length}자로 입력해 주세요.",
    )
    return value


def number(key, label, low=0, high=999999999999):
    value = field(key, label)
    require(
        value.isascii() and value.isdigit() and low <= int(value) <= high,
        f"{label} 항목은 {low:,}~{high:,} 사이의 정수로 입력해 주세요.",
    )
    return int(value)


def area():
    value = field("area", "면적")
    require(
        re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,2})?", value) and float(value) > 0,
        "면적은 0보다 큰 수로 소수 둘째 자리까지 입력해 주세요.",
    )
    return float(value)


def money_fields():
    return dict(
        deposit=number("deposit", "보증금"),
        rent=number("rent", "월세"),
        fee=number("fee", "관리비"),
    )


def phone(value):
    require(
        re.fullmatch(r"0[0-9]{1,2}-?[0-9]{3,4}-?[0-9]{4}", value),
        "연락처 형식을 확인해 주세요.",
    )
    return encrypt(value)


def day(key, label, low=None, high=None):
    value = field(key, label)
    try:
        valid = date.fromisoformat(value).isoformat() == value
    except ValueError:
        valid = False
    require(
        valid and (not low or low <= value) and (not high or value <= high),
        f"{label} 날짜를 확인해 주세요."
        + (f" {low}부터 가능합니다." if low else "")
        + (f" {high}까지 가능합니다." if high else ""),
    )
    return value


def check_version(item):
    require(request.form.get("version") == str(item["version"] if item else 0))


def roles(*allowed):
    def wrap(fn):
        @wraps(fn)
        def inner(*args, **kwargs):
            if not g.user:
                abort(401)
            if allowed and g.user["role"] not in allowed:
                abort(403)
            return fn(*args, **kwargs)

        return inner

    return wrap


def owned(row):
    if not row or (not g.staff and row["tenant_id"] != g.user["id"]):
        abort(404)
    return row


def done(message, url):
    flash(message)
    return redirect(url, code=303)
