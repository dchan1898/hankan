"""python run.py demo | init | serve | backup | restore"""

import argparse
import secrets
import shutil
import tempfile
from datetime import date, timedelta
from getpass import getpass
from pathlib import Path

from hankan import create_app
from hankan.auth import create_user
from hankan.backup import restore, schedule, snapshot
from hankan.core import Invalid, db, insert, now, one, photos_dir, today, write


def populate_demo():
    """가상 계정과 매물을 격리된 시연 DB에만 준비한다."""
    start = date.fromisoformat(today())

    def after(days):
        return (start + timedelta(days=days)).isoformat()

    db().execute("BEGIN IMMEDIATE")
    passwords = {}
    people = [
        ("owner", "정순자", "owner"),
        ("family", "정민수", "family"),
        ("tenant", "김하늘", "tenant"),
        ("demo01", "김도윤", "tenant"),
        ("demo02", "이서연", "tenant"),
        ("demo03", "박지민", "tenant"),
    ]
    for i, (login, name, role) in enumerate(people):
        password = secrets.token_hex(6)
        create_user(login, password, name, f"010-0000-000{i}", role)
        if i < 3:
            passwords[login] = password
    insert(
        "unit",
        dict(
            id=1,
            address="한칸로 12",
            detail="1층 상가 · 가상 주소",
            floor=1,
            area=66,
            deposit=20000000,
            rent=800000,
            fee=50000,
            available=today(),
            public=1,
        ),
    )
    shutil.copyfile(
        Path(__file__).parent / "hankan" / "static" / "shop.webp",
        photos_dir() / "example.webp",
    )
    insert("photos", dict(filename="example.webp", created=now()))
    for i, entry in enumerate(people[3:]):
        user = one("SELECT * FROM users WHERE login=?", entry[0])
        insert(
            "applications",
            dict(
                tenant_id=user["id"],
                name=user["name"],
                contact=user["contact"],
                movein=after(10 + i * 3),
                interview=after(1 + i),
                months=24 if i == 1 else 12,
                status="면담 예정" if i == 1 else "검토 중",
                created=now(),
            ),
        )
    db().commit()
    return passwords


def setup_accounts():
    if one("SELECT id FROM users WHERE role='owner'"):
        raise SystemExit("이미 초기 설정을 마쳤습니다.")
    db().execute("BEGIN IMMEDIATE")
    for role, label in [("owner", "임대인"), ("family", "가족 관리자")]:
        print(label + " 계정 설정")
        login = input("아이디 > ").strip()
        name = input("이름 > ").strip()
        contact = input("연락처 > ").strip()
        password = getpass("새 비밀번호 (10자 이상) > ")
        if password != getpass("비밀번호 확인 > "):
            raise Invalid("비밀번호가 일치하지 않습니다.")
        create_user(login, password, name, contact, role)
    db().commit()
    print("설정 완료. python run.py serve 명령으로 시작하세요.")


def serve(app, port):
    with app.app_context():
        if not one("SELECT 1 FROM users WHERE role='owner'"):
            raise SystemExit("python run.py init 명령으로 초기 계정을 먼저 등록하세요.")
        write("DELETE FROM sessions WHERE expires <= unixepoch()")
    stop = schedule(app)
    try:
        app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
    finally:
        stop.set()


def main():
    parser = argparse.ArgumentParser(description="한칸 임대 관리")
    parser.add_argument(
        "command", choices=["demo", "init", "serve", "backup", "restore"]
    )
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    if args.command == "restore":
        if not all([args.source, args.key, args.home]):
            parser.error("restore --source 백업폴더 --key 연락처키 --home 새폴더")
        restore(args.source, args.key, args.home)
        print("복구 완료", args.home)
    elif args.command == "demo":
        with tempfile.TemporaryDirectory(prefix="hankan-") as temp:
            app = create_app(temp, demo=True)
            with app.app_context():
                passwords = populate_demo()
            print("가상 매물과 계정입니다. 종료하면 시연 데이터가 사라집니다.")
            for login, password in passwords.items():
                print(f"{login:10}  {password}")
            print(f"http://127.0.0.1:{args.port}", flush=True)
            serve(app, args.port)
    else:
        app = create_app(args.home)
        if args.command == "serve":
            serve(app, args.port)
        else:
            with app.app_context():
                if args.command == "init":
                    setup_accounts()
                else:
                    print(snapshot(manual=True))


if __name__ == "__main__":
    try:
        main()
    except Invalid as exc:
        raise SystemExit(str(exc)) from exc
