from calendar import monthrange
from datetime import date, timedelta

from flask import Blueprint, g, render_template, request

from .core import (
    OPEN,
    STAFF,
    area,
    check_version,
    day,
    done,
    field,
    insert,
    money_fields,
    now,
    one,
    owned,
    require,
    roles,
    rows,
    update,
    write,
)
from .unit import active

bp = Blueprint("contracts", __name__)


def get_lease(key):
    return owned(one("SELECT * FROM contracts WHERE id=?", key))


def end_date(start, months):
    d = date.fromisoformat(start)
    year, offset = divmod(d.year * 12 + d.month - 1 + months, 12)
    require(year <= 9999, "희망 기간이 너무 깁니다.")
    limit = monthrange(year, offset + 1)[1]
    last = date(year, offset + 1, min(d.day, limit))
    return (last - timedelta(days=int(d.day <= limit))).isoformat()


@bp.get("/contracts")
@roles()
def listing():
    if g.staff:
        items = rows("SELECT * FROM contracts ORDER BY id DESC")
        ready = rows("""SELECT * FROM applications a WHERE a.status='승인' AND NOT EXISTS
        (SELECT 1 FROM contracts WHERE app_id=a.id AND status='초안')""")
    else:
        items = rows(
            "SELECT * FROM contracts WHERE tenant_id=? ORDER BY id DESC", g.user["id"]
        )
        ready = []
    return render_template(
        "contracts.html",
        title="계약 관리" if g.staff else "내 계약",
        items=items,
        ready=ready,
    )


@bp.route("/contracts/new/<int:app_id>", methods=["GET", "POST"])
@bp.route("/contracts/<int:key>/edit", methods=["GET", "POST"])
@roles(*STAFF)
def draft(app_id=None, key=None):
    old = get_lease(key) if key else None
    if old:
        require(old["status"] == "초안", "초안만 변경할 수 있습니다.")
        app_id = old["app_id"]
    item = one("SELECT * FROM applications WHERE id=? AND status='승인'", app_id)
    owner = one("SELECT * FROM users WHERE role='owner' AND enabled=1")
    room = one("SELECT * FROM unit WHERE deleted=0")
    require(
        item and room and owner and not active(),
        "승인된 신청과 임대인 계정이 필요합니다.",
    )
    require(
        old
        or not one("SELECT 1 FROM contracts WHERE app_id=? AND status='초안'", app_id),
        "작성 중인 초안을 선택해 주세요.",
    )
    if request.method == "GET":
        start = max(g.today, item["movein"])
        values = old or {
            **dict(room),
            "address": room["address"] + " " + room["detail"],
            "start": start,
            "end": end_date(start, item["months"]),
            "movein": start,
            "version": 0,
            "termination": "",
            "terms": "",
        }
        return render_template(
            "draft.html", title="계약 초안 작성", item=item, owner=owner, c=values
        )
    check_version(old)
    start = day("start", "계약 시작일")
    end = day("end", "계약 종료일", start)
    data = dict(
        owner=owner["name"],
        owner_phone=owner["contact"],
        tenant=item["name"],
        tenant_phone=item["contact"],
        address=field("address", "목적물", 260),
        area=area(),
        **money_fields(),
        start=start,
        end=end,
        movein=day("movein", "입주일", start, end),
        termination=field("termination", "해제·해지 조건", 2000),
        terms=field("terms", "특약", 2000),
        handled_by=g.user["id"],
    )
    if old:
        update("contracts", key, dict(**data, version=old["version"] + 1))
    else:
        key = insert(
            "contracts",
            dict(
                **data,
                owner_id=owner["id"],
                tenant_id=item["tenant_id"],
                app_id=app_id,
                author=g.user["id"],
                created=now(),
            ),
        )
    return done(
        "초안을 저장했습니다. 서명 확인 후 계약을 확정하세요.", f"/contracts/{key}"
    )


@bp.get("/contracts/<int:key>")
@bp.get("/contracts/<int:key>/print")
@roles()
def detail(key):
    return render_template(
        "contract.html",
        title="계약서",
        c=get_lease(key),
        printing=request.path.endswith("/print"),
    )


@bp.post("/contracts/<int:key>/confirm")
@roles(*STAFF)
def confirm(key):
    c = get_lease(key)
    check_version(c)
    require(request.form.get("signed") == "yes", "오프라인 서명 여부를 확인해 주세요.")
    require(
        c["status"] == "초안"
        and not active()
        and one(
            """SELECT 1 FROM applications a JOIN unit u ON u.id=a.unit_id
                WHERE a.id=? AND a.tenant_id=? AND a.unit_id=? AND a.status='승인' AND NOT u.deleted""",
            c["app_id"],
            c["tenant_id"],
            c["unit_id"],
        )
    )
    operator = g.user["id"]
    stamp = now()
    update(
        "contracts",
        key,
        dict(
            status="확정",
            confirmed=stamp,
            handled_by=operator,
            version=c["version"] + 1,
        ),
    )
    update(
        "applications",
        c["app_id"],
        dict(status="계약 연결", handled_by=operator, handled_at=stamp),
    )
    write(
        f"""UPDATE applications SET status='모집 마감',reason='다른 신청자의 계약이 확정되었습니다.',
        handled_at=?,handled_by=? WHERE status IN {OPEN}""",
        stamp,
        operator,
    )
    write(
        """UPDATE contracts SET status='취소',reason='모집 마감',cancelled=?,handled_by=?,
          version=version+1 WHERE status='초안'""",
        stamp,
        operator,
    )
    write("UPDATE unit SET public=0,version=version+1")
    return done("계약을 확정하고 공개 모집을 마감했습니다.", f"/contracts/{key}")


@bp.post("/contracts/<int:key>/cancel")
@roles(*STAFF)
def cancel(key):
    c = get_lease(key)
    check_version(c)
    reason = field("reason", "취소 사유", 500)
    if c["status"] == "확정":
        require(
            c["start"] > g.today and request.form.get("agreed") == "yes",
            "계약 시작 전, 당사자 간 합의가 확인된 경우만 취소할 수 있습니다.",
        )
        update(
            "applications",
            c["app_id"],
            dict(
                status="모집 마감",
                reason=reason,
                handled_by=g.user["id"],
                handled_at=now(),
            ),
        )
        write("UPDATE unit SET public=0,version=version+1")
    else:
        require(c["status"] == "초안")
    update(
        "contracts",
        key,
        dict(
            status="취소",
            cancelled=now(),
            reason=reason,
            handled_by=g.user["id"],
            version=c["version"] + 1,
        ),
    )
    return done("계약을 취소하고 기록을 보관했습니다.", "/contracts")
