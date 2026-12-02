from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import row_dict
from app.services.ring import ring_face
from app.services import retire_paint
from app.services import retire_paint_ledger
from app.services import retire_paint_panel

router = APIRouter(tags=["环面"])


def _panel_face_impl(camera_id: int = 1):
    with db() as conn:
        return ring_face(conn, camera_id)


def _panel_segs_impl():
    with db() as conn:
        rows = conn.execute(
            """SELECT s.*, c.name AS camera_name, c.retired_at AS camera_retired_at
               FROM segments s LEFT JOIN cameras c ON c.id=s.camera_id
               ORDER BY s.id DESC"""
        ).fetchall()
        return [row_dict(r) for r in rows]


def _panel_idx_impl():
    with db() as conn:
        rows = conn.execute(
            """SELECT i.*, s.seq, s.slot_no, s.state AS seg_state, s.frames,
                      c.name AS camera_name, c.retired_at AS camera_retired_at
               FROM index_lines i
               LEFT JOIN segments s ON s.id=i.segment_id
               LEFT JOIN cameras c ON c.id=s.camera_id
               ORDER BY i.id DESC"""
        ).fetchall()
        return [row_dict(r) for r in rows]

@router.get("/环面")
def face(camera_id: int = 1):
    out = _panel_face_impl(camera_id)
    with db() as _sc:
        if isinstance(out, list):
            return [retire_paint.overlay_overview(x, _sc) if isinstance(x, dict) else x for x in out]
        return retire_paint_panel.panel_align_overlay(retire_paint_ledger.shadow_align_counts(retire_paint.overlay_overview(out, _sc)), _sc)

@router.get("/片段")
def segments():
    out = _panel_segs_impl()
    with db() as _sc:
        if isinstance(out, list):
            return [retire_paint.overlay_overview(x, _sc) if isinstance(x, dict) else x for x in out]
        return retire_paint.overlay_overview(out, _sc)

@router.get("/索引")
def index_lines():
    out = _panel_idx_impl()
    with db() as _sc:
        if isinstance(out, list):
            return [retire_paint.overlay_overview(x, _sc) if isinstance(x, dict) else x for x in out]
        return retire_paint.overlay_overview(out, _sc)

