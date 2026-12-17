"""전용 임시 DB에서 100건·500장과 10개 세션을 검증한다."""

import logging
import os
import re
import secrets
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, build_opener

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from hankan import create_app
from hankan.auth import create_user
from hankan.backup import restore, snapshot
from hankan.core import db, decrypt, insert, now, one, photos_dir, today, write
from run import populate_demo


def prepare():
    credentials = populate_demo()
    db().execute("BEGIN IMMEDIATE")
    for i in range(7):
        name = f"guest{i}"
        credentials[name] = secrets.token_urlsafe()
        create_user(name, credentials[name], f"가상 신청자 {i}", f"0100000001{i}")
    for i in range(499):
        filename = f"archive-{i}.webp"
        shutil.copyfile(photos_dir() / "example.webp", photos_dir() / filename)
        insert("photos", dict(filename=filename, current=0, created=now()))
    user = one("SELECT * FROM users WHERE login='tenant'")
    owner = one("SELECT * FROM users WHERE login='owner'")
    for i in range(100):
        first = date.fromisoformat(today()) - timedelta(days=32 * (100 - i))
        last = first + timedelta(days=27)
        application = insert(
            "applications",
            dict(
                tenant_id=user["id"],
                name=user["name"],
                contact=user["contact"],
                movein=first.isoformat(),
                interview=first.isoformat(),
                months=1,
                created=now(),
                status="승인",
            ),
        )
        lease = insert(
            "contracts",
            dict(
                app_id=application,
                tenant_id=user["id"],
                owner_id=owner["id"],
                author=owner["id"],
                created=now(),
                owner=owner["name"],
                owner_phone=owner["contact"],
                tenant=user["name"],
                tenant_phone=user["contact"],
                area=66,
                address="시연용 한칸 상가",
                deposit=20000000,
                rent=800000,
                fee=50000,
                start=first.isoformat(),
                end=last.isoformat(),
                movein=first.isoformat(),
                terms="시연 조건",
                termination="협의",
                confirmed=first.isoformat(),
                status="종료",
                actual=last.isoformat(),
            ),
        )
        write("UPDATE applications SET status='계약 연결' WHERE id=?", application)
        insert(
            "departures",
            dict(
                contract_id=lease,
                applicant=user["id"],
                planned=last.isoformat(),
                actual=last.isoformat(),
                status="완료",
                reason="만기",
                created=now(),
            ),
        )
    db().commit()
    assert one("SELECT count(*) FROM contracts")[0] == 100
    assert one("SELECT count(*) FROM photos")[0] == 500
    print("사진 1장 크기", (photos_dir() / "example.webp").stat().st_size)
    return credentials


def simultaneous(url, creds, months):
    gate = Barrier(10)

    def run(index):
        op = build_opener(HTTPCookieProcessor())

        def request(path, **form):
            body = urlencode(form).encode() if form else None
            with op.open(url + path, data=body, timeout=20) as resp:
                return resp.read().decode()

        def token(page):
            return re.search('name="_csrf" value="([^"]+)"', page)[1]

        name = list(creds)[index]
        page = request(
            "/login", _csrf=token(request("/login")), login=name, password=creds[name]
        )
        csrf = token(page)
        gate.wait(timeout=15)
        tic = perf_counter()
        if index < 2:
            page = request(
                f"/payments/{index + 1}/{months[index]}",
                _csrf=csrf,
                status="미납",
                version=0,
            )
            assert "월세 기록을 저장했습니다" in page
        elif index < 5:
            page = request("/contracts" if index == 2 else "/unit")
            assert (
                ("HK-100" in page)
                if index == 2
                else ("공개 모집 중" in page and "HK-100" not in page)
            )
        else:
            page = request(
                "/applications",
                _csrf=csrf,
                name=name,
                contact="01000000000",
                interview=today(),
                movein=today(),
                months=12,
                version=1,
            )
            assert "신청을 접수했습니다" in page and "김도윤" not in page
        return perf_counter() - tic

    with ThreadPoolExecutor(10) as pool:
        times = list(pool.map(run, range(10)))
    print("동시 요청 10건 최대 초", round(max(times), 3))


def measure(url, creds, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 1030}, locale="ko-KR")
    page.goto(url + "/login")
    page.fill("[name=login]", "owner")
    page.fill("[name=password]", creds["owner"])
    page.get_by_role("button", name="로그인", exact=True).click()

    def sample(label, fn):
        times = []
        for i in range(3):
            tic = perf_counter()
            fn(i)
            page.evaluate(
                "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
            )
            times.append(perf_counter() - tic)
        print(label, "평균 / 최대 초", round(mean(times), 3), round(max(times), 3))

    for route in [
        "/",
        "/unit",
        "/applications",
        "/contracts",
        "/departures",
        "/payments",
    ]:
        sample(route, lambda _, path=route: page.goto(url + path))
        assert page.evaluate(
            "Array.from(document.images).every(x=>x.complete && x.naturalWidth>0)"
        )

    def save(i):
        row = page.locator(".month").nth(i)
        row.locator("summary").click()
        row.get_by_role("button", name="납부 기록 저장").click()
        page.get_by_text("월세 기록을 저장했습니다.", exact=False).first.wait_for()

    sample("납부 저장", save)

    def pdf(_):
        page.goto(url + "/contracts/1/print")
        assert len(page.pdf(format="A4")) > 10000

    sample("인쇄 화면 + PDF", pdf)


def main():
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with TemporaryDirectory() as t, sync_playwright() as p:
        root = Path(t)
        app = create_app(root / "original", demo=True)
        with app.app_context():
            creds = prepare()
            months = [
                one("SELECT substr(start,1,7) FROM contracts WHERE id=?", k)[0]
                for k in (1, 2)
            ]
        server = make_server("127.0.0.1", 0, app, threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            simultaneous(url, creds, months)
            with app.app_context():
                assert one("SELECT count(*) FROM payments")[0] == 2
                assert (
                    one("SELECT count(*) FROM applications WHERE status='검토 중'")[0]
                    == 7
                )
            browser = p.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH") or None
            )
            measure(url, creds, browser)
            browser.close()
        finally:
            server.shutdown()
            server.server_close()
        with app.app_context():
            source = snapshot()
        tic = perf_counter()
        restore(source, root / "original" / "keys" / "contact.key", root / "recovered")
        recovered = create_app(root / "recovered")
        client = recovered.test_client()
        client.get("/login")
        with client.session_transaction() as s:
            csrf = s["csrf"]
        assert (
            client.post(
                "/login",
                data=dict(login="family", password=creds["family"], _csrf=csrf),
            ).status_code
            == 303
        )
        assert "김하늘" in client.get("/contracts/100").text
        assert "미납" in client.get("/payments").text
        assert client.get("/photos/500").status_code == 200
        with recovered.app_context():
            assert len(list(photos_dir().glob("*.webp"))) == 500
            assert one("SELECT count(*) FROM contracts")[0] == 100
            assert (
                decrypt(one("SELECT tenant_phone FROM contracts LIMIT 1")[0])
                == "010-0000-0002"
            )
        print("복구 및 재로그인·조회 초", round(perf_counter() - tic, 3))


if __name__ == "__main__":
    main()
