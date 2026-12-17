from flask import Blueprint, g, render_template, request

from .core import (
    STAFF,
    day,
    done,
    field,
    insert,
    now,
    one,
    owned,
    require,
    roles,
    rows,
    update,
    write,
)

bp = Blueprint("departures", __name__)


@bp.get("/departures")
@roles()
def listing():
    sql = """SELECT d.*,c.tenant,c.start,c.end FROM departures d JOIN contracts c ON c.id=d.contract_id """
    lease = None
    if g.staff:
        items = rows(sql + "ORDER BY d.id DESC")
    else:
        items = rows(sql + "WHERE c.tenant_id=? ORDER BY d.id DESC", g.user["id"])
        lease = one(
            """SELECT * FROM contracts c WHERE tenant_id=? AND status='확정' AND start<=?
            AND NOT EXISTS(SELECT 1 FROM departures d WHERE d.contract_id=c.id AND d.status IN ('승인','접수'))""",
            g.user["id"],
            g.today,
        )
    return render_template(
        "departures.html",
        title="퇴거 관리" if g.staff else "퇴거 신청",
        items=items,
        lease=lease,
    )


@bp.post("/departures/request/<int:key>")
@roles("tenant")
def apply(key):
    c = owned(one("SELECT * FROM contracts WHERE id=?", key))
    require(
        c["status"] == "확정" and c["start"] <= g.today,
        "시작된 확정 계약에서만 퇴거를 신청할 수 있습니다.",
    )
    planned = day("planned", "퇴거 예정일", g.today)
    require(
        planned <= c["end"] or request.form.get("late") == "yes",
        "계약 종료일 이후입니다. 일정 협의 안내에 확인해 주세요.",
    )
    insert(
        "departures",
        dict(
            contract_id=key,
            applicant=g.user["id"],
            planned=planned,
            reason=field("reason", "신청 사유", 500),
            created=now(),
        ),
    )
    return done("퇴거 신청이 접수됐습니다.", "/departures")


@bp.post("/departures/<int:key>")
@roles(*STAFF)
def process(key):
    item = one("SELECT * FROM departures WHERE id=?", key)
    status = field("status", "처리 상태")
    require(item)
    if status == item["status"] == "완료":
        return done("이미 완료된 퇴거입니다.", "/departures")
    lease = one(
        "SELECT * FROM contracts WHERE id=? AND status='확정'", item["contract_id"]
    )
    require(lease)
    if status == "완료":
        require(
            item["status"] == "승인" and request.form.get("checked") == "yes",
            "실제 퇴거를 확인하세요.",
        )
        actual = day("actual", "실제 퇴거일", lease["start"], g.today)
        update(
            "departures",
            key,
            dict(
                status=status,
                actual=actual,
                completed_by=g.user["id"],
                completed_at=now(),
            ),
        )
        update(
            "contracts",
            lease["id"],
            dict(
                status="종료",
                actual=actual,
                handled_by=g.user["id"],
                version=lease["version"] + 1,
            ),
        )
        write("UPDATE unit SET public=0,version=version+1")
        return done("퇴거를 완료했습니다. 공실은 비공개입니다.", "/unit")
    require(item["status"] == "접수" and status in ("승인", "반려"))
    update(
        "departures",
        key,
        dict(
            status=status,
            feedback=field("feedback", "반려 사유", 500) if status == "반려" else None,
            handler=g.user["id"],
            handled_at=now(),
        ),
    )
    return done(f"퇴거 신청을 {status} 처리했습니다.", "/departures")
