from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import row_dict
from app.services.retire import retire_camera
from app.services import retire_paint

router = APIRouter(tags=["机位"])


class CameraIn(BaseModel):
    name: str
    mount: str


def _panel_cams_list_impl(include_retired: bool = False):
    with db() as conn:
        sql = """SELECT c.*, m.label AS card_label, m.slot_count
                 FROM cameras c
                 LEFT JOIN media_cards m ON m.camera_id=c.id
                 {where}
                 ORDER BY c.id"""
        rows = conn.execute(
            sql.format(where="" if include_retired else "WHERE c.retired_at IS NULL")
        ).fetchall()
        return [row_dict(r) for r in rows]


@router.post("/机位")
def add_camera(body: CameraIn):
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO cameras(name, mount, rec_state) VALUES (?,?, '停录')",
            (body.name.strip(), body.mount.strip()),
        )
        cid = cur.lastrowid
        conn.execute(
            "INSERT INTO media_cards(camera_id, label, slot_count) VALUES (?,?,4)",
            (cid, f"{body.name.strip()}卡"),
        )
        row = conn.execute("SELECT * FROM cameras WHERE id=?", (cid,)).fetchone()
        return row_dict(row)


def _panel_start_impl(camera_id: int):
    from app.services.ring import start_rec

    with db() as conn:
        return start_rec(conn, camera_id)


def _panel_stop_impl(camera_id: int):
    from app.services.ring import stop_rec

    with db() as conn:
        return stop_rec(conn, camera_id)


def _panel_retire_impl(camera_id: int):
    with db() as conn:
        return retire_camera(conn, camera_id)

@router.post("/机位/{camera_id}/开录")
def start(camera_id: int):
    out = _panel_start_impl(camera_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return retire_paint.after_action(_sc, out)

@router.post("/机位/{camera_id}/停录")
def stop(camera_id: int):
    out = _panel_stop_impl(camera_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return retire_paint.after_action(_sc, out)

@router.post("/机位/{camera_id}/撤机")
def retire(camera_id: int):
    out = _panel_retire_impl(camera_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return retire_paint.after_action(_sc, out)

@router.get("/机位")
def list_cameras(include_retired: bool = False):
    out = _panel_cams_list_impl(include_retired)
    with db() as _sc:
        if isinstance(out, list):
            return [retire_paint.overlay_overview(x, _sc) if isinstance(x, dict) else x for x in out]
        return retire_paint.overlay_overview(out, _sc)

