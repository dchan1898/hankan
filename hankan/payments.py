from flask import Blueprint, g, render_template, request

from .core import (
    STAFF,
    check_version,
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
)

bp = Blueprint("payments", __name__)


def months(c):
    if c["status"] not in ("확정", "종료"):
        return []
    start = c["start"][:7]
    last = min(c["end"], c["actual"] or c["end"], g.today)[:7]
    result = []
    while start <= last:
        result.append(start)
        y, m = map(int, start.split("-"))
        if y == 9999 and m == 12:
            break
        start = f"{y + m // 12:04d}-{m % 12 + 1:02d}"
    return result[::-1]


def unpaid_count():
    return one(
        """SELECT count(*) FROM payments p JOIN contracts c ON c.id=p.contract_id
        WHERE c.status IN ('확정','종료') AND p.status='미납' AND p.month BETWEEN
        substr(c.start,1,7) AND substr(min(c.end,coalesce(c.actual,c.end),?),1,7)""",
        g.today,
    )[0]


@bp.get("/payments")
@roles()
def ledger():
    sql = "SELECT * FROM contracts WHERE status!='초안'"
    if g.staff:
        leases = rows(sql + " ORDER BY id DESC")
    else:
        leases = rows(sql + " AND tenant_id=? ORDER BY id DESC", g.user["id"])
    groups = []
    only = request.args.get("filter") == "unpaid"
    for c in leases:
        records = {
            p["month"]: p
            for p in rows(
                "SELECT * FROM payments WHERE contract_id=? ORDER BY month DESC",
                c["id"],
            )
        }
        entries = [(month, records.pop(month, None)) for month in months(c)]
        unpaid = [pair for pair in entries if pair[1] and pair[1]["status"] == "미납"]
        if only and not unpaid:
            continue
        if c["status"] == "취소" and not records:
            continue
        groups.append(
            (
                c,
                unpaid if only else entries,
                len(unpaid),
                [] if only else records.values(),
            )
        )
    return render_template(
        "payments.html",
        title="납부 관리" if g.staff else "내 납부 이력",
        groups=groups,
        only=only,
    )


@bp.post("/payments/<int:key>/<month>")
@roles(*STAFF)
def save(key, month):
    lease = owned(one("SELECT * FROM contracts WHERE id=?", key))
    require(month in months(lease), "납부를 기록할 수 없는 기간입니다.")
    old = one("SELECT * FROM payments WHERE contract_id=? AND month=?", key, month)
    check_version(old)
    status = field("status", "납부 상태")
    require(
        status in ("납부", "미납") or (old and status == "미등록"),
        "납부 상태를 선택해 주세요.",
    )
    values = dict(
        status=status,
        changed=now(),
        handler=g.user["id"],
        paid=day("paid", "실제 납부일", high=g.today) if status == "납부" else None,
        reason=field("reason", "정정 사유", 500) if old else None,
        version=old["version"] + 1 if old else 1,
    )
    if old:
        payment = old["id"]
        update("payments", payment, values)
    else:
        payment = insert("payments", dict(contract_id=key, month=month, **values))
    insert("payment_log", dict(payment_id=payment, **values))
    return done(f"{month} 월세 기록을 저장했습니다.", "/payments")
