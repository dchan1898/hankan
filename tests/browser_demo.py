"""시연 환경에서 브라우저 두 세션으로 역할 간 업무를 차례대로 실행한다."""

import argparse
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from run import create_app, populate_demo


def exercise(browser, url, accounts, output):
    errors = []

    def open_page(role, width):
        context = browser.new_context(
            viewport={"width": width, "height": 1030}, locale="ko-KR"
        )
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "response",
            lambda res: (
                errors.append(str(res.status) + res.url) if res.status >= 400 else None
            ),
        )
        page.goto(url + "/login")
        page.locator("[name=login]").fill(role)
        page.locator("[name=password]").fill(accounts[role])
        click(page, "로그인")
        return page

    def click(page, name):
        page.get_by_role("button", name=name, exact=True).click()
        page.wait_for_load_state("load")

    def capture(page, filename):
        page.evaluate("document.fonts.ready")
        assert not page.evaluate("document.documentElement.scrollWidth>innerWidth"), (
            page.url
        )
        assert page.evaluate(
            "Array.from(document.images).every(img=>img.complete && img.naturalWidth>0)"
        )
        page.screenshot(
            path=output / (filename + ".jpg"), type="jpeg", quality=90, full_page=True
        )

    owner = open_page("owner", 1440)
    tenant = open_page("tenant", 390)
    t = perf_counter()
    owner.goto(url + "/")
    print("dashboard", round(perf_counter() - t, 3))
    capture(owner, "overview")
    tenant.goto(url + "/unit")
    capture(tenant, "tenant")
    click(tenant, "입주 신청하기")
    assert tenant.get_by_text("검토 중", exact=True).count() == 1
    owner.goto(url + "/applications")
    owner.locator("#search").fill("김하늘")
    click(owner, "승인")
    owner.get_by_role("link", name="계약서 작성", exact=True).click()
    owner.locator("[name=termination]").fill(
        "계약 종료 및 해지는 당사자 간 협의 내용을 따릅니다."
    )
    owner.locator("[name=terms]").fill("시설을 변경할 때는 사전에 협의합니다.")
    click(owner, "초안 저장")
    assert owner.get_by_text("서명 전 초안", exact=True).count() == 1
    owner.locator("[name=signed]").check()
    click(owner, "계약 확정")
    owner.goto(url + "/contracts/1")
    capture(owner, "contract")
    t = perf_counter()
    owner.get_by_role("link", name="PDF 출력").click()
    owner.pdf(path=output / "contract.pdf", format="A4", print_background=True)
    print("pdf", round(perf_counter() - t, 3))
    tenant.goto(url + "/contracts/1")
    assert tenant.get_by_text("확정", exact=True).count() == 1
    owner.goto(url + "/payments")
    owner.locator("summary").click()
    t = perf_counter()
    click(owner, "납부 기록 저장")
    print("save", round(perf_counter() - t, 3))
    t = perf_counter()
    tenant.goto(url + "/payments")
    print("ledger", round(perf_counter() - t, 3))
    assert tenant.get_by_text("납부", exact=True).count() == 1
    capture(tenant, "payment")
    tenant.goto(url + "/departures")
    tenant.locator("[name=reason]").fill("사업장 이전")
    click(tenant, "퇴거 신청하기")
    owner.goto(url + "/departures")
    click(owner, "퇴거 승인")
    owner.goto(url + "/departures")
    capture(owner, "departure")
    owner.locator("[name=checked]").check()
    click(owner, "퇴거 완료")
    assert owner.get_by_text("비공개", exact=True).count() == 1
    click(owner, "공개 모집 시작")
    tenant.goto(url + "/unit")
    assert tenant.get_by_text("입주 신청하기", exact=True).count() == 1
    for page in [tenant, owner]:
        for route in [
            "/",
            "/unit",
            "/contracts",
            "/payments",
            "/applications",
            "/departures",
            "/contracts/1",
        ]:
            page.goto(url + route)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                page.url
            )
    assert not errors, errors
    print("완료 · 재모집 및 화면 폭 검사 통과")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    output.mkdir(exist_ok=True, parents=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with TemporaryDirectory() as tmp, sync_playwright() as p:
        app = create_app(tmp, demo=True)
        with app.app_context():
            accounts = populate_demo()
        server = make_server("127.0.0.1", 0, app, threaded=True)
        Thread(target=server.serve_forever, daemon=True).start()
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        print("Chromium", browser.version)
        try:
            exercise(
                browser, f"http://127.0.0.1:{server.server_port}", accounts, output
            )
        finally:
            browser.close()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
