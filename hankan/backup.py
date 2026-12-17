"""읽기 전용 스냅샷을 만들고 새 경로에만 복구한다."""

import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from threading import Event, Thread

from flask import Blueprint, current_app, render_template

from .core import STAFF, db, now, photos_dir, roles, today

bp = Blueprint("backup", __name__)


def backups():
    return sorted(
        (p for p in current_app.config["BACKUPS"].glob("????-??*") if p.is_dir()),
        reverse=True,
    )


@bp.get("/backups")
@roles(*STAFF)
def status():
    report = current_app.config["BACKUPS"] / "status.txt"
    return render_template(
        "backups.html",
        title="계정과 백업",
        copies=backups(),
        result=report.read_text("utf-8")
        if report.exists()
        else "첫 백업을 기다리고 있습니다.",
    )


def snapshot(manual=False):
    root = current_app.config["BACKUPS"]
    dest = root / (now().replace(":", "-").replace(" ", "_") if manual else today()[:7])
    if dest.exists():
        return dest
    tmp = Path(tempfile.mkdtemp(dir=root, prefix=".staging-"))
    try:
        (tmp / "photos").mkdir()
        # 사진은 삭제하거나 덮어쓰지 않는다. DB 스냅샷에 연결된 파일만 복사한다.
        output = sqlite3.connect(tmp / "hankan.sqlite")
        try:
            db().backup(output)
            output.execute("DELETE FROM sessions")
            output.commit()
            for (name,) in output.execute("SELECT filename FROM photos"):
                shutil.copyfile(photos_dir() / name, tmp / "photos" / name)
            output.execute("PRAGMA journal_mode=DELETE")
        finally:
            output.close()
        tmp.rename(dest)
        (root / "status.txt").write_text(now() + "  백업 완료", "utf-8")
        return dest
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        (root / "status.txt").write_text(
            now() + "  백업 실패 · 저장 공간과 사진을 확인하세요.", "utf-8"
        )
        raise


def schedule(app):
    def worker():
        while not stop.is_set():
            with app.app_context():
                try:
                    snapshot()
                except Exception:
                    app.logger.exception("월간 백업 실패")
            stop.wait(3600)

    stop = Event()
    Thread(target=worker, daemon=True).start()
    return stop


def restore(source, key, target):
    from . import create_app

    source, key, target = map(lambda p: Path(p).resolve(), (source, key, target))
    if target.exists():
        raise FileExistsError("복구할 경로는 새 폴더여야 합니다.")
    if not (source / "hankan.sqlite").is_file() or not key.is_file():
        raise FileNotFoundError("백업과 연락처 키 파일을 확인하세요.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp) / "restore"
        (root / "keys").mkdir(parents=True)
        shutil.copyfile(key, root / "keys" / "contact.key")
        os.chmod(root / "keys" / "contact.key", 0o600)
        shutil.copytree(source, root / "data")
        with create_app(root).app_context():
            if (
                db().execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or db().execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("백업의 데이터 무결성을 확인하세요.")
            for (name,) in db().execute("SELECT filename FROM photos"):
                if not (photos_dir() / name).is_file():
                    raise FileNotFoundError("백업의 사진 파일이 누락됐습니다.")
            db().execute("DELETE FROM sessions")
        root.rename(target)
