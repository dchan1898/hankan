from flask import Blueprint, g, render_template, request

from .core import (
    OPEN,
    STAFF,
    check_version,
    day,
    done,
    field,
    insert,
    now,
    number,
    one,
    phone,
    require,
    roles,
    rows,
    update,
    write,
)
from .unit import available

bp = Blueprint("applications", __name__)
NEXT = {
    "검토 중": ["면담 예정", "승인", "거절"],
    "면담 예정": ["승인", "거절"],
    "승인": ["거절"],
}


@bp.get("/applications")
@roles()
def listing():
    sql = """SELECT a.*, c.id AS draft FROM applications a
        LEFT JOIN contracts c ON c.app_id=a.id AND c.status='초안' """
    if g.staff:
        items = rows(sql + "ORDER BY a.id DESC")
    else:
        items = rows(sql + "WHERE a.tenant_id=? ORDER BY a.id DESC", g.user["id"])
    return render_template(
        "applications.html",
        title="입주 신청" if g.staff else "내 입주 신청",
        items=items,
        transitions=NEXT,
    )


@bp.post("/applications")
@roles("tenant")
def apply():
    room = available()
    require(room, "모집이 마감되었습니다.")
    check_version(room)
    require(
        not one(
            f"SELECT id FROM applications WHERE tenant_id=? AND status IN {OPEN}",
            g.user["id"],
        ),
        "이미 진행 중인 입주 신청이 있습니다.",
    )
    insert(
        "applications",
        dict(
            tenant_id=g.user["id"],
            name=field("name", "신청자 이름", 40),
            contact=phone(field("contact", "연락처")),
            movein=day("movein", "입주 희망일", max(room["available"], g.today)),
            months=number("months", "희망 기간", 1, 1200),
            interview=day("interview", "면담 희망일", g.today),
            created=now(),
        ),
    )
    return done(
        "신청을 접수했습니다. 처리 상태는 여기에서 확인하세요.", "/applications"
    )


@bp.post("/applications/<int:key>")
@roles(*STAFF)
def process(key):
    item = one("SELECT * FROM applications WHERE id=?", key)
    status = field("status", "처리 상태")
    require(
        item
        and item["status"] == request.form.get("previous")
        and status in NEXT.get(item["status"], [])
    )
    reason = None
    if status == "거절":
        reason = field("reason", "거절 사유", 500)
        write(
            """UPDATE contracts SET status='취소',cancelled=?,reason=?,handled_by=?,version=version+1
                 WHERE app_id=? AND status='초안'""",
            now(),
            reason,
            g.user["id"],
            key,
        )
    update(
        "applications",
        key,
        dict(status=status, reason=reason, handled_by=g.user["id"], handled_at=now()),
    )
    return done(f"신청을 {status} 상태로 변경했습니다.", "/applications")
