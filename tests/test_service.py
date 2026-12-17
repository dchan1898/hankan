"""요구사항별 HTTP 통합 시험. 가상 데이터와 격리된 임시 경로만 사용한다."""

import io
import secrets
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier

import pytest
from cryptography.exceptions import InvalidTag
from PIL import Image

from hankan import create_app
from hankan.auth import create_user
from hankan.backup import restore, snapshot
from hankan.core import decrypt, one, photos_dir, rows, today, write
from run import populate_demo


def offset(days=0):
    return (date.fromisoformat(today()) + timedelta(days=days)).isoformat()


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("seed")
    with create_app(root, demo=True).app_context():
        passwords = populate_demo()
        passwords["other"] = secrets.token_urlsafe(15)
        create_user("other", passwords["other"], "가상임차인", "01000000222")
    return root, passwords


@pytest.fixture
def app(sample, tmp_path):
    root, passwords = sample
    target = tmp_path / "instance"
    shutil.copytree(root, target)
    app = create_app(target, demo=True)
    app.testing = True
    app.config["TEST_LOGINS"] = passwords
    return app


def post(client, path, **data):
    with client.session_transaction() as s:
        data["_csrf"] = s["csrf"]
    return client.post(path, data=data).status_code


def login(app, name):
    c = app.test_client()
    c.get("/login")
    assert (
        post(c, "/login", login=name, password=app.config["TEST_LOGINS"][name]) == 303
    )
    c.get("/", follow_redirects=True)
    return c


@pytest.fixture
def owner(app):
    return login(app, "owner")


@pytest.fixture
def tenant(app):
    return login(app, "tenant")


def apply(c, **changes):
    values = dict(
        name="김하늘",
        contact="010-0000-0002",
        movein=today(),
        interview=today(),
        months=12,
        version=1,
    )
    return post(c, "/applications", **(values | changes))


def approve(c, key=4):
    return post(c, f"/applications/{key}", previous="검토 중", status="승인")


def draft(c, key=4, **changes):
    start = changes.get("start", today())
    values = dict(
        version=0,
        area="66",
        address="시연 상가 1층",
        deposit=20000000,
        rent=800000,
        fee=50000,
        movein=start,
        start=start,
        end=offset(364),
        termination="별도 협의",
        terms="시설 변경 시 협의",
    )
    return post(c, f"/contracts/new/{key}", **(values | changes))


def confirm(c, key=1):
    return post(c, f"/contracts/{key}/confirm", version=1, signed="yes")


def lease(owner, tenant, **changes):
    assert apply(tenant) == 303
    assert approve(owner) == 303
    assert draft(owner, **changes) == 303
    assert confirm(owner) == 303


def pay(c, status="미납", version=0, month=None, **values):
    return post(
        c,
        f"/payments/1/{month or today()[:7]}",
        status=status,
        version=version,
        **values,
    )


def room(c, **changes):
    data = dict(
        version=1,
        address="가상 상가",
        detail="1층",
        floor=1,
        area=66,
        deposit=20000000,
        rent=900000,
        fee=50000,
        available=today(),
    )
    return post(c, "/unit/edit", **(data | changes))


def leave(tenant, **changes):
    return post(
        tenant,
        "/departures/request/1",
        **(dict(planned=today(), reason="사업장 이전") | changes),
    )


def finish(owner, key=1, actual=None):
    return post(
        owner,
        f"/departures/{key}",
        status="완료",
        actual=actual or today(),
        checked="yes",
    )


def image():
    f = io.BytesIO()
    Image.new("RGB", (48, 48), "seagreen").save(f, "PNG")
    f.seek(0)
    return f, "image.png"


def test_empty_room_registration_and_publish(tmp_path):
    app = create_app(tmp_path / "empty")
    password = secrets.token_urlsafe()
    with app.app_context():
        create_user("owner", password, "임대인", "01000000000", "owner")
    app.config["TEST_LOGINS"] = {"owner": password}
    c = login(app, "owner")
    assert c.get("/unit/edit").status_code == 200
    assert room(c, version=0, images=image()) == 303
    guest = app.test_client()
    assert guest.get("/photos/1").status_code == 404
    assert post(c, "/unit/publish", version=1) == 303
    assert guest.get("/photos/1").status_code == 200
    assert post(c, "/unit/delete", version=2) == 303
    assert room(c, version=3) == 303
    assert guest.get("/photos/1").status_code == 404
    assert c.get("/photos/1").status_code == 200


def test_photo_cap_type_and_rollback(app, owner):
    assert room(owner, images=[image(), (io.BytesIO(b"not image"), "bad.jpg")]) == 422
    with app.app_context():
        assert len(list(photos_dir().iterdir())) == 1
        assert one("SELECT rent FROM unit")[0] == 800000
    assert room(owner, images=[image() for _ in range(10)]) == 422
    assert room(owner, images=[image() for _ in range(9)]) == 303
    assert room(owner, version=2, remove=1, images=image()) == 303
    assert app.test_client().get("/photos/1").status_code == 404
    with app.app_context():
        assert one("SELECT count(*) FROM photos WHERE current")[0] == 10
        assert one("SELECT count(*) FROM photos")[0] == 11


def test_signup_cannot_select_role_and_signout_revokes_cookie(app):
    client = app.test_client()
    client.get("/signup")
    password = secrets.token_urlsafe()
    assert (
        post(
            client,
            "/signup",
            role="owner",
            name="신청인",
            login="new",
            contact="01000000100",
            password=password,
        )
        == 303
    )
    with app.app_context():
        user = one("SELECT * FROM users WHERE login='new'")
        assert user["role"] == "tenant" and user["password"] != password
        assert b"01000000100" not in user["contact"]
        assert decrypt(user["contact"]) == "01000000100"
    assert post(client, "/login", login="new", password=password) == 303
    assert client.get("/contracts").status_code == 200
    name = app.config["SESSION_COOKIE_NAME"]
    old = client.get_cookie(name).value
    assert client.post("/logout").status_code == 400
    assert post(client, "/logout") == 303
    client.set_cookie(name, old)
    assert client.get("/contracts").status_code == 401


def test_access_control(app, tenant, owner):
    other = login(app, "other")
    lease(owner, tenant)
    for path in ["/contracts/1", "/contracts/1/print"]:
        assert other.get(path).status_code == 404
        assert app.test_client().get(path).status_code == 401
        assert tenant.get(path).status_code == 200
    assert "김하늘" not in other.get("/applications").text
    assert other.get("/photos/1").status_code == 404
    assert leave(other) == 404
    assert tenant.get("/backups").status_code == 403
    assert tenant.get("/unit/edit").status_code == 403
    assert pay(tenant) == 403
    assert approve(tenant, 3) == 403
    assert owner.get("/photos/1").status_code == 200
    assert post(owner, "/unit/publish", version=2) == 422


@pytest.mark.parametrize(
    "invalid",
    [
        {"months": 0},
        {"months": "3.5"},
        {"interview": ""},
        {"movein": "2026-02-30"},
        {"contact": "hello"},
        {"name": ""},
    ],
)
def test_invalid_application(tenant, invalid):
    assert apply(tenant, **invalid) == 422


def test_availability_and_application_review(app, tenant, owner):
    assert room(owner, available=offset(2)) == 303
    assert apply(tenant, version=2) == 422
    assert apply(tenant, version=2, movein=offset(2), interview=offset(-1)) == 422
    assert apply(tenant, version=2, movein=offset(2)) == 303
    assert apply(tenant, version=2, movein=offset(3)) == 422
    assert post(owner, "/unit/delete", version=2) == 422
    assert post(owner, "/applications/4", previous="검토 중", status="면담 예정") == 303
    assert approve(owner) == 422
    assert post(owner, "/applications/4", previous="면담 예정", status="승인") == 303
    assert draft(owner, start=offset(2)) == 303
    assert post(owner, "/applications/4", previous="승인", status="거절") == 422
    assert (
        post(
            owner,
            "/applications/4",
            previous="승인",
            status="거절",
            reason="일정 불일치",
        )
        == 303
    )
    assert confirm(owner) == 422
    assert post(owner, "/unit/hide", version=2) == 303
    assert apply(tenant, version=3, movein=offset(3)) == 422
    with app.app_context():
        assert one("SELECT status FROM contracts")[0] == "취소"


def test_contract_signatures_integrity_and_rewrite(app, tenant, owner):
    family = login(app, "family")
    assert apply(tenant) == 303
    assert draft(owner) == 422
    assert approve(family) == 303
    for bad in [
        dict(end=offset(-1)),
        dict(movein=offset(370)),
        dict(fee=-1),
        dict(terms=""),
    ]:
        assert draft(family, **bad) == 422
    assert draft(family) == 303
    assert post(owner, "/contracts/1/confirm", version=1) == 422
    assert post(owner, "/contracts/1/cancel", version=1, reason="재작성") == 303
    assert draft(family) == 303
    assert approve(owner, 1) == 303
    assert draft(owner, 1) == 303
    assert confirm(family, 2) == 303
    assert confirm(owner, 3) == 422
    assert post(family, "/contracts/2/edit") == 422
    assert room(owner, version=2) == 303
    with app.app_context():
        c = one("SELECT * FROM contracts WHERE id=2")
        assert c["owner_id"] == 1 and c["author"] == 2 and c["rent"] == 800000
        assert one("SELECT status FROM contracts WHERE id=3")[0] == "취소"
        assert one("SELECT count(*) FROM applications WHERE status='모집 마감'")[0] == 3
        with pytest.raises(sqlite3.IntegrityError):
            write("UPDATE contracts SET rent=1 WHERE id=2")


def test_cancel_before_start(tenant, owner, app):
    lease(owner, tenant, start=offset(1))
    assert leave(tenant) == 422
    assert post(owner, "/contracts/1/cancel", version=2, reason="양측 합의") == 422
    assert (
        post(owner, "/contracts/1/cancel", version=2, agreed="yes", reason="양측 합의")
        == 303
    )
    assert pay(owner) == 422
    with app.app_context():
        assert one("SELECT public FROM unit")[0] == 0


def test_payment_corrections(owner, tenant, app):
    lease(owner, tenant, start=offset(-60))
    assert pay(owner, month=offset(50)[:7]) == 422
    assert pay(owner, status="납부") == 422
    assert pay(owner, status="납부", paid=offset(1)) == 422
    assert pay(owner) == 303
    assert "미납 <strong>1회" in tenant.get("/payments").text
    assert pay(owner, status="납부", paid=today()) == 422
    assert pay(owner, status="납부", paid=today(), version=1) == 422
    assert (
        pay(owner, status="납부", paid=offset(-36), version=1, reason="이체 확인")
        == 303
    )
    assert pay(owner, status="미등록", version=2, reason="내역 확인 취소") == 303
    assert "미납 <strong>0회" in tenant.get("/payments").text
    with app.app_context():
        assert one("SELECT count(*) FROM payment_log")[0] == 3
        assert one("SELECT count(*) FROM payments")[0] == 1


def test_departure_reject_confirm_relist_and_preserve(owner, tenant, app):
    lease(owner, tenant, start=offset(-90))
    assert leave(tenant, planned=offset(-1)) == 422
    assert leave(tenant, planned=offset(366)) == 422
    assert leave(tenant, planned=offset(366), late="yes") == 303
    assert leave(tenant) == 409
    assert post(owner, "/departures/1", status="반려") == 422
    assert post(owner, "/departures/1", status="반려", feedback="일정 재협의") == 303
    assert leave(tenant) == 303
    assert finish(owner, 2) == 422
    assert pay(owner) == 303
    assert post(owner, "/departures/2", status="승인") == 303
    assert "임대 중" in owner.get("/").text
    assert finish(owner, 2, offset(1)) == 422
    assert finish(owner, 2, offset(-100)) == 422
    assert finish(owner, 2, offset(-40)) == 303
    assert finish(owner, 2) == 303
    assert "집계 제외" in tenant.get("/payments").text
    assert "미납으로 확인된 달이 없습니다" in owner.get("/payments?filter=unpaid").text
    assert pay(owner, version=1, reason="기간 외") == 422
    assert pay(owner, month=offset(-60)[:7]) == 303
    assert apply(tenant, version=3) == 422
    assert post(owner, "/unit/publish", version=3) == 303
    assert apply(tenant, version=4) == 303
    assert (
        post(
            owner,
            "/applications/5",
            previous="검토 중",
            status="거절",
            reason="일정 충돌",
        )
        == 303
    )
    assert post(owner, "/unit/delete", version=4) == 303
    assert tenant.get("/contracts/1/print").status_code == 200
    with app.app_context():
        assert not rows("PRAGMA foreign_key_check")


def test_failure_rolls_back_multiple_updates(app, owner, tenant):
    assert apply(tenant) == 303 and approve(owner) == 303 and draft(owner) == 303
    with app.app_context():
        write(
            """CREATE TRIGGER fail BEFORE UPDATE ON unit BEGIN SELECT RAISE(ABORT,'stop'); END"""
        )
    assert confirm(owner) == 409
    with app.app_context():
        assert one("SELECT status FROM contracts")[0] == "초안"
        assert one("SELECT status FROM applications WHERE id=4")[0] == "승인"
        write("DROP TRIGGER fail")
    assert confirm(owner) == 303 and leave(tenant) == 303
    assert post(owner, "/departures/1", status="승인") == 303
    with app.app_context():
        write(
            """CREATE TRIGGER fail BEFORE UPDATE ON unit BEGIN SELECT RAISE(ABORT,'stop'); END"""
        )
    assert finish(owner) == 409
    with app.app_context():
        assert one("SELECT status FROM contracts")[0] == "확정"
        assert one("SELECT status FROM departures")[0] == "승인"


def test_backup_restore(app, owner, tenant, tmp_path):
    lease(owner, tenant)
    assert pay(owner) == 303
    with app.app_context():
        dest = snapshot()
        assert snapshot() == dest
        key = Path(app.instance_path).parent / "keys" / "contact.key"
        assert not list(dest.rglob("*.key"))
    wrong = tmp_path / "wrong.key"
    wrong.write_bytes(secrets.token_bytes(32))
    with pytest.raises(InvalidTag):
        restore(dest, wrong, tmp_path / "wrong")
    target = tmp_path / "restored"
    restore(dest, key, target)
    with pytest.raises(FileExistsError):
        restore(dest, key, target)
    recovered = create_app(target, demo=True)
    recovered.config["TEST_LOGINS"] = app.config["TEST_LOGINS"]
    with recovered.app_context():
        assert one("SELECT count(*) FROM sessions")[0] == 0
        assert decrypt(one("SELECT tenant_phone FROM contracts")[0]) == "010-0000-0002"
    c = login(recovered, "family")
    assert c.get("/backups").status_code == 200
    assert c.get("/photos/1").data == owner.get("/photos/1").data
    assert "김하늘" in c.get("/contracts/1").text
    assert "미납 <strong>1회" in c.get("/payments").text


def test_concurrent_confirmation_and_payment(app, owner, tenant):
    assert apply(tenant) == 303 and approve(owner) == 303 and draft(owner) == 303
    assert approve(owner, 1) == 303 and draft(owner, 1) == 303
    family = login(app, "family")
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda args: confirm(*args), [(owner, 1), (family, 2)]))
        assert sorted(results) == [303, 422]
    with app.app_context():
        active = one("SELECT id FROM contracts WHERE status='확정'")[0]
    barrier = Barrier(10)

    def compete(index):
        c = app.test_client()
        cookie = app.config["SESSION_COOKIE_NAME"]
        src = owner if index % 2 else family
        c.set_cookie(cookie, src.get_cookie(cookie).value)
        barrier.wait(timeout=5)
        return post(c, f"/payments/{active}/{today()[:7]}", status="미납", version=0)

    with ThreadPoolExecutor(10) as pool:
        assert sorted(pool.map(compete, range(10))) == [303] + [422] * 9
    with app.app_context():
        assert one("SELECT count(*) FROM payments")[0] == 1


def test_edited_draft_needs_renewed_review(app, owner, tenant):
    assert apply(tenant) == 303 and approve(owner) == 303 and draft(owner) == 303
    edited = dict(
        version=1,
        area="66.5",
        address="약정 위치",
        deposit=12000000,
        rent=700000,
        fee=60000,
        start=today(),
        end=offset(80),
        movein=today(),
        termination="당사자 확인",
        terms="수정된 조건",
    )
    assert post(owner, "/contracts/1/edit", **edited) == 303
    assert confirm(owner) == 422
    assert post(owner, "/contracts/1/confirm", version=2, signed="yes") == 303
    assert "수정된 조건" in tenant.get("/contracts/1/print").text
    assert (
        post(owner, "/contracts/1/cancel", version=3, reason="시작 후", agreed="yes")
        == 422
    )


def test_failed_payment_log_preserves_old_entry(app, owner, tenant):
    lease(owner, tenant)
    assert pay(owner) == 303
    with app.app_context():
        write("""CREATE TRIGGER fail BEFORE INSERT ON payment_log
                 BEGIN SELECT RAISE(ABORT,'log write failure'); END""")
    assert pay(owner, status="납부", version=1, reason="이체 확인", paid=today()) == 409
    with app.app_context():
        assert tuple(one("SELECT status, version FROM payments")) == ("미납", 1)
        assert one("SELECT count(*) FROM payment_log")[0] == 1


def test_after_planned_end_wait_for_actual_departure(app, owner, tenant):
    lease(owner, tenant, start=offset(-90), end=offset(-50))
    assert "퇴거 확인 필요" in owner.get("/").text
    assert pay(owner) == 422
    assert pay(owner, month=offset(-60)[:7]) == 303
    assert leave(tenant, late="yes") == 303
    assert post(owner, "/departures/1", status="승인") == 303
    assert finish(owner) == 303
    assert pay(owner) == 422
    with app.app_context():
        assert one("SELECT public FROM unit")[0] == 0
