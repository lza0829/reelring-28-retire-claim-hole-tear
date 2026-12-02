from __future__ import annotations
from fastapi import HTTPException
from app.services.common import now_iso, row_dict
from app.services.ring import open_segment


def retire_camera(conn, camera_id: int):
    """撤机。

    只有空洞不算还没收口：停录、没有写入中，就允许撤。
    撤是软撤，片段册和索引页一行都不动，只是机位和卡从架上退下；
    撤成功之后这台不能再送帧（见 ring.camera）。
    """
    cam = conn.execute("SELECT * FROM cameras WHERE id=?", (camera_id,)).fetchone()
    if not cam:
        raise HTTPException(404, "机位不存在")
    if cam["retired_at"] is not None:
        raise HTTPException(409, "机位已撤")

    seg = open_segment(conn, camera_id)
    if seg or cam["rec_state"] == "录制中":
        # 在写、还在录，都算没收口；这一路拒绝时手上什么都不改。
        if seg:
            raise HTTPException(409, "还有在写片段，不能撤")
        raise HTTPException(409, "还在录，不能撤")

    at = now_iso()
    conn.execute(
        "UPDATE cameras SET retired_at=?, rec_state='停录' WHERE id=? AND retired_at IS NULL",
        (at, camera_id),
    )
    conn.execute(
        "UPDATE media_cards SET retired_at=? WHERE camera_id=? AND retired_at IS NULL",
        (at, camera_id),
    )
    return {
        "ok": True,
        "camera": row_dict(conn.execute("SELECT * FROM cameras WHERE id=?", (camera_id,)).fetchone()),
        "at": at,
    }
