import io
from uuid import uuid4

from flask import Blueprint, abort, g, redirect, render_template, request, send_file
from PIL import Image, ImageOps

from .core import (
    OPEN,
    STAFF,
    Invalid,
    area,
    check_version,
    day,
    done,
    field,
    insert,
    money_fields,
    now,
    number,
    one,
    photos_dir,
    require,
    roles,
    rows,
    update,
    write,
)
from .payments import unpaid_count

bp = Blueprint("unit", __name__)


def active():
    return one("SELECT * FROM contracts WHERE status='확정'")


def available():
    return (
        one("SELECT * FROM unit WHERE public AND NOT deleted") if not active() else None
    )


def overview():
    room = one("SELECT * FROM unit WHERE NOT deleted") if g.staff else available()
    lease = active() if g.staff else None
    state = "공실" if room else "미등록"
    if lease:
        state = "계약 예정" if g.today < lease["start"] else "임대 중"
    photos = rows("SELECT * FROM photos WHERE current ORDER BY id") if room else []
    return dict(room=room, photos=photos, state=state, lease=lease)


@bp.get("/")
def dashboard():
    if not g.staff:
        return redirect("/unit")
    data = overview()
    tasks = []

    def task(icon, title, body, url):
        tasks.append((icon, title, body, url))

    count = one(f"SELECT count(*) FROM applications WHERE status IN {OPEN}")[0]
    unpaid = unpaid_count()
    lease = data["lease"]
    if lease:
        leaving = one("SELECT status FROM departures WHERE status IN ('접수','승인')")
        if leaving or lease["end"] < g.today:
            task(
                "door",
                "퇴거 확인이 필요해요",
                "실제 퇴거 후 완료해 주세요.",
                "/departures",
            )
        task(
            "wallet",
            "월세 납부 내역 확인",
            "입금 내역을 확인한 후 기록하세요.",
            "/payments",
        )
        task(
            "file",
            "계약 기간과 조건 확인",
            f"계약 종료 예정일 {lease['end']}",
            f"/contracts/{lease['id']}",
        )
    else:
        if one("SELECT 1 FROM contracts WHERE status='초안'"):
            task(
                "file",
                "계약 초안이 준비됐어요",
                "서명을 확인한 뒤 확정하세요.",
                "/contracts",
            )
        if count:
            task(
                "users",
                f"진행 중인 입주 신청 {count}건",
                "신청자의 희망 조건을 확인하세요.",
                "/applications",
            )
            task(
                "calendar",
                "면담 희망일 확인",
                "전화나 대면으로 일정을 조율하세요.",
                "/applications",
            )
        room = data["room"]
        if not room:
            task(
                "building",
                "상가를 등록해 주세요",
                "임대 조건과 사진을 준비하세요.",
                "/unit/edit",
            )
        elif room["public"]:
            task(
                "building",
                "모집 조건 확인",
                "금액과 입주 가능일을 확인하세요.",
                "/unit",
            )
        else:
            task(
                "building",
                "모집 공개 준비",
                "임대 조건 확인 후 직접 공개하세요.",
                "/unit",
            )
    if unpaid:
        task(
            "wallet",
            f"미납 내역 {unpaid}건",
            "확인된 미납만 집계해요.",
            "/payments?filter=unpaid",
        )
    return render_template(
        "dashboard.html",
        title="전체 현황",
        tasks=tasks,
        count=count,
        unpaid=unpaid,
        **data,
    )


@bp.get("/unit")
def listing():
    mine = g.user and one(
        f"SELECT * FROM applications WHERE tenant_id=? AND status IN {OPEN}",
        g.user["id"],
    )
    return render_template(
        "unit.html",
        title="공실 관리" if g.staff else "공실 둘러보기",
        mine=mine,
        **overview(),
    )


@bp.get("/photos/<int:key>")
def photo(key):
    item = one("SELECT * FROM photos WHERE id=?", key)
    if not item or (not g.staff and (not item["current"] or not available())):
        abort(404)
    return send_file(photos_dir() / item["filename"], mimetype="image/webp")


def save_photo(upload):
    content = upload.read(5 * 1024 * 1024 + 1)
    require(
        len(content) <= 5 * 1024 * 1024, "사진은 한 장에 5MB까지 등록할 수 있습니다."
    )
    try:
        with Image.open(io.BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as img:
            require(
                img.width * img.height <= 20_000_000,
                "2천만 화소 이하의 사진을 선택해 주세요.",
            )
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1800, 1400))
            img.info.clear()
            name = uuid4().hex + ".webp"
            path = photos_dir() / name
            g.new_files.append(path)
            img.save(path, "WEBP", quality=85)
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError) as e:
        raise Invalid("올바른 JPG, PNG, WebP 사진을 선택해 주세요.") from e
    insert("photos", dict(filename=name, created=now()))


@bp.route("/unit/edit", methods=["GET", "POST"])
@roles(*STAFF)
def edit():
    old = one("SELECT * FROM unit")
    if request.method == "GET":
        return render_template(
            "unit_form.html",
            title="상가 정보 수정" if old and not old["deleted"] else "상가 등록",
            version=old["version"] if old else 0,
            **overview(),
        )
    check_version(old)
    data = dict(
        address=field("address", "주소"),
        detail=field("detail", "상세 위치"),
        floor=number("floor", "층", 1, 1),
        area=area(),
        available=day("available", "입주 가능일"),
        **money_fields(),
    )
    if old:
        update("unit", 1, dict(**data, deleted=0, version=old["version"] + 1))
    else:
        insert("unit", dict(id=1, **data))
    for key in request.form.getlist("remove"):
        write("UPDATE photos SET current=0 WHERE id=? AND current=1", key)
    files = [f for f in request.files.getlist("images") if f.filename]
    require(
        one("SELECT count(*) FROM photos WHERE current")[0] + len(files) <= 10,
        "현재 사진은 최대 10장입니다.",
    )
    for upload in files:
        save_photo(upload)
    return done("상가 정보를 저장했습니다.", "/unit")


@bp.post("/unit/<action>")
@roles(*STAFF)
def change(action):
    room = one("SELECT * FROM unit WHERE deleted=0")
    require(room and not active(), "확정 계약이 있거나 상가가 없습니다.")
    check_version(room)
    require(action in ("publish", "hide", "delete"), "잘못된 요청입니다.")
    if action == "delete":
        require(
            not one(f"SELECT 1 FROM applications WHERE status IN {OPEN}")
            and not one("SELECT 1 FROM contracts WHERE status='초안'"),
            "진행 중인 신청과 계약 초안을 먼저 정리해 주세요.",
        )
        write("UPDATE photos SET current=0")
    write(
        "UPDATE unit SET public=?, deleted=?, version=version+1",
        action == "publish",
        action == "delete",
    )
    return done(
        {
            "publish": "공개 모집을 시작했습니다.",
            "hide": "모집을 비공개로 전환했습니다.",
            "delete": "상가를 삭제 처리했습니다. 기존 이력은 유지됩니다.",
        }[action],
        "/unit",
    )
