"""撤机走查（脚本）。

单子：前挡已停录，片段册上还有一条空洞，索引那行仍是未提交，后挡另有一条自己的空洞。
先在现机位册（当前实现）上跑，必须失败；改到和所听的成败一致才算过。

所听的成败：
  * 只有空洞、没有写入中 —— 允许撤。空洞不算还没收口；片段和索引行留在册上。
  * 有写入中 —— 必拒；拒绝时不能把那段收成已封口、也不能补交索引。
  * 后挡自己的空洞 —— 撤前挡不得动它。
  * 撤到一半断开 —— 机位仍在、空洞还在；进程拉起后成败还在。
"""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from app.config import DB_PATH

FRONT = "前挡"
BACK = "后挡"


# ---------- 读册子 ----------

def _cams(client):
    r = client.get("/api/机位")
    assert r.status_code == 200, r.text
    return r.json()


def _cam(client, name):
    for c in _cams(client):
        if c["name"] == name:
            return c
    return None


def _cam_id(client, name):
    c = _cam(client, name)
    assert c is not None, f"机位册上没有 {name}"
    return c["id"]


def _segments(client):
    r = client.get("/api/片段")
    assert r.status_code == 200, r.text
    return r.json()


def _holes(client, camera_id):
    return [s for s in _segments(client) if s["camera_id"] == camera_id and s["state"] == "空洞"]


def _index_rows_all(client):
    r = client.get("/api/索引")
    assert r.status_code == 200, r.text
    return r.json()


def _index_rows(client, segment_id):
    return [i for i in _index_rows_all(client) if i["segment_id"] == segment_id]


def _card_row(client, camera_id):
    r = client.get("/api/卡面")
    assert r.status_code == 200, r.text
    for row in r.json():
        if row["camera_id"] == camera_id:
            return row
    return None


def _push(client, camera_id):
    return client.post("/api/采集/送帧", json={"camera_id": camera_id})


def _retire(client, camera_id):
    return client.post(f"/api/机位/{camera_id}/撤机")


def _stop(client, camera_id):
    return client.post(f"/api/机位/{camera_id}/停录")


def _rejected(res):
    return res.status_code in (404, 409)


# ---------- 摆局 ----------

def _make_hole(client, camera_id, frames=3):
    """开录 → 送几帧（未封口）→ 停录 → 掉电成空洞。"""
    assert client.post(f"/api/机位/{camera_id}/开录").status_code == 200
    for _ in range(frames):
        r = _push(client, camera_id)
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "写入中", r.json()
    assert _stop(client, camera_id).status_code == 200
    assert client.post("/api/掉电", json={"camera_id": camera_id}).status_code == 200


def _front_with_hole(client, frames=3):
    """前挡：停录 + 一条空洞 + 索引未提交；后挡：另一条自己的空洞。"""
    front = _cam_id(client, FRONT)
    back = _cam_id(client, BACK)
    _make_hole(client, front, frames)
    _make_hole(client, back, frames)

    front_holes = _holes(client, front)
    back_holes = _holes(client, back)
    assert len(front_holes) == 1, front_holes
    assert len(back_holes) == 1, back_holes
    assert front_holes[0]["index_state"] == "未提交"
    assert [i["state"] for i in _index_rows(client, front_holes[0]["id"])] == ["未提交"]
    assert [i["state"] for i in _index_rows(client, back_holes[0]["id"])] == ["未提交"]
    return {"front": front, "back": back, "hole": front_holes[0], "back_hole": back_holes[0]}


def _ledger(client, camera_id):
    """片段册和索引页上这台的全部行，用于比对撤机前后。"""
    segs = sorted(
        (
            (s["id"], s["camera_id"], s["slot_no"], s["seq"], s["state"], s["frames"], s["index_state"])
            for s in _segments(client)
            if s["camera_id"] == camera_id
        ),
        key=lambda x: x[0],
    )
    seg_ids = {s[0] for s in segs}
    idx = sorted(
        (
            (i["id"], i["segment_id"], i["state"], i["at"])
            for i in _index_rows_all(client)
            if i["segment_id"] in seg_ids
        ),
        key=lambda x: x[0],
    )
    return segs, idx


def _open_writing_segment(camera_id, slot=3):
    conn = sqlite3.connect(DB_PATH)
    try:
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM segments WHERE camera_id=?", (camera_id,)
        ).fetchone()[0]
        seg_id = conn.execute(
            """INSERT INTO segments(camera_id, slot_no, seq, state, frames, index_state, opened_at)
               VALUES (?,?,?,'写入中',2,'未提交','2026-12-02T00:00:00Z')""",
            (camera_id, slot, seq),
        ).lastrowid
        conn.execute(
            "INSERT INTO index_lines(segment_id, state, at) VALUES (?, '未提交', '2026-12-02T00:00:00Z')",
            (seg_id,),
        )
        conn.commit()
        return seg_id
    finally:
        conn.close()


def _segment_row(seg_id):
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute(
            "SELECT state, frames, index_state FROM segments WHERE id=?", (seg_id,)
        ).fetchone()
    finally:
        conn.close()


def _trigger_guard(sql: str):
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()


def _drop_trigger(name: str):
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.commit()
    finally:
        conn.close()


def _restart(client) -> TestClient:
    from app.main import app

    return TestClient(app)


# ---------- 1. 只有空洞：允许撤 ----------

def test_hole_only_retire_is_allowed(client):
    s = _front_with_hole(client)
    front, hole = s["front"], s["hole"]

    res = _retire(client, front)
    assert res.status_code == 200, (
        f"只有空洞、没有写入中时撤机被拒（{res.status_code} {res.text}），"
        "和走查里听到的「允许撤」相反"
    )

    assert _cam(client, FRONT) is None
    holes = _holes(client, front)
    assert len(holes) == 1 and holes[0]["id"] == hole["id"]
    idx = _index_rows(client, hole["id"])
    assert len(idx) == 1 and idx[0]["state"] == "未提交"
    assert idx[0]["camera_name"] == FRONT
    card = _card_row(client, front)
    if card is not None:
        assert (card["sealed"], card["writing"], card["holes"]) == (0, 0, 0), card
    assert _rejected(_push(client, front)), _push(client, front).text


# ---------- 2. 有写入中：必拒，且不得封口 ----------

def test_writing_segment_always_rejects_and_stays_open(client):
    s = _front_with_hole(client)
    front = s["front"]
    seg_id = _open_writing_segment(front)
    before = _segment_row(seg_id)

    first = _retire(client, front)
    assert first.status_code == 409, first.text
    second = _retire(client, front)
    assert second.status_code == 409, second.text

    assert _segment_row(seg_id) == before == ("写入中", 2, "未提交")
    assert _cam(client, FRONT) is not None
    assert [h["id"] for h in _holes(client, front)] == [s["hole"]["id"]]


def test_rejected_retire_leaves_three_places_and_push_unchanged(client):
    s = _front_with_hole(client)
    front, hole = s["front"], s["hole"]
    _open_writing_segment(front)

    before_card = _card_row(client, front)
    before_push = _push(client, front)
    assert before_push.status_code == 409
    before_push_body = before_push.json()

    assert _retire(client, front).status_code == 409

    assert _cam(client, FRONT) is not None
    assert [h["id"] for h in _holes(client, front)] == [hole["id"]]
    assert [i["state"] for i in _index_rows(client, hole["id"])] == ["未提交"]
    after_card = _card_row(client, front)
    assert (after_card["slot_count"], after_card["holes"], after_card["sealed"], after_card["writing"]) == (
        before_card["slot_count"], before_card["holes"], before_card["sealed"], before_card["writing"],
    )
    after_push = _push(client, front)
    assert after_push.status_code == before_push.status_code == 409
    assert after_push.json() == before_push_body


# ---------- 3. 后挡自己的空洞不被删 ----------

def test_back_camera_hole_untouched(client):
    s = _front_with_hole(client)
    back, back_hole = s["back"], s["back_hole"]
    before = _ledger(client, back)

    assert _retire(client, s["front"]).status_code == 200

    assert _ledger(client, back) == before
    holes = _holes(client, back)
    assert len(holes) == 1
    assert holes[0]["id"] == back_hole["id"]
    assert [i["state"] for i in _index_rows(client, holes[0]["id"])] == ["未提交"]
    assert _cam(client, BACK) is not None


# ---------- 4. 撤到一半断开 ----------

def test_crash_at_commit_keeps_camera_and_holes(client):
    s = _front_with_hole(client)
    front = s["front"]
    segs_before, idx_before = _ledger(client, front)

    _trigger_guard(
        """CREATE TRIGGER retire_crash AFTER UPDATE OF retired_at ON cameras
           WHEN NEW.retired_at IS NOT NULL
           BEGIN SELECT RAISE(ROLLBACK, 'simulated crash'); END;"""
    )
    crashed = False
    try:
        _retire(client, front)
    except Exception:
        # 进程在这里断开（事务被 RAISE(ROLLBACK) 回滚）
        crashed = True
    finally:
        _drop_trigger("retire_crash")
    assert crashed
    assert _cam(client, FRONT) is not None
    assert [h["id"] for h in _holes(client, front)] == [s["hole"]["id"]]
    assert _ledger(client, front) == (segs_before, idx_before)


def test_retire_does_not_touch_segments_or_index_lines(client):
    """撤机不是资产报废：允许撤时，片段行和索引行一个字节都不改。"""
    s = _front_with_hole(client)
    front = s["front"]
    segs_before, idx_before = _ledger(client, front)

    _trigger_guard(
        """CREATE TRIGGER ledger_guard_seg BEFORE UPDATE ON segments
           BEGIN SELECT RAISE(ROLLBACK, 'segments must not be touched'); END;
           CREATE TRIGGER ledger_guard_seg_del BEFORE DELETE ON segments
           BEGIN SELECT RAISE(ROLLBACK, 'segments must not be touched'); END;
           CREATE TRIGGER ledger_guard_idx BEFORE UPDATE ON index_lines
           BEGIN SELECT RAISE(ROLLBACK, 'index_lines must not be touched'); END;
           CREATE TRIGGER ledger_guard_idx_del BEFORE DELETE ON index_lines
           BEGIN SELECT RAISE(ROLLBACK, 'index_lines must not be touched'); END;"""
    )
    try:
        res = _retire(client, front)
    finally:
        _drop_trigger("ledger_guard_seg")
        _drop_trigger("ledger_guard_seg_del")
        _drop_trigger("ledger_guard_idx")
        _drop_trigger("ledger_guard_idx_del")

    assert res.status_code == 200, res.text
    assert _cam(client, FRONT) is None
    assert _ledger(client, front) == (segs_before, idx_before)
    assert [h["id"] for h in _holes(client, front)] == [s["hole"]["id"]]


def test_retired_id_is_not_reused(client):
    """撤掉的机位编号不能被后来登记的机位接手，否则「对原编号送帧」会被收下。"""
    s = _front_with_hole(client)
    front = s["front"]
    assert _retire(client, front).status_code == 200

    for n in range(2):
        r = client.post("/api/机位", json={"name": f"补位{n}", "mount": "侧向"})
        assert r.status_code == 200, r.text
        assert r.json()["id"] != front, "撤掉的编号被新登记的机位接走了"

    assert _rejected(_push(client, front))
    assert _cam(client, FRONT) is None


# ---------- 5. 重启后成败还在 ----------

def test_outcome_survives_restart(client):
    s = _front_with_hole(client)
    front, back = s["front"], s["back"]
    hole, back_hole = s["hole"], s["back_hole"]
    assert _retire(client, front).status_code == 200

    with _restart(client) as c2:
        assert _cam(c2, FRONT) is None
        assert [h["id"] for h in _holes(c2, front)] == [hole["id"]]
        assert [i["state"] for i in _index_rows(c2, hole["id"])] == ["未提交"]
        assert _rejected(_push(c2, front))
        assert _cam(c2, BACK) is not None
        assert [h["id"] for h in _holes(c2, back)] == [back_hole["id"]]
        card = _card_row(c2, front)
        if card is not None:
            assert (card["sealed"], card["writing"], card["holes"]) == (0, 0, 0)


def test_rejection_after_restart_still_rejects_and_keeps_open(client):
    s = _front_with_hole(client)
    front = s["front"]
    seg_id = _open_writing_segment(front)
    assert _retire(client, front).status_code == 409

    with _restart(client) as c2:
        assert _retire(c2, front).status_code == 409
        assert _segment_row(seg_id) == ("写入中", 2, "未提交")
        assert _cam(c2, FRONT) is not None
        assert [h["id"] for h in _holes(c2, front)] == [s["hole"]["id"]]


# ---------- 6. 只属于撤机的整条走查 ----------

def test_retire_walkthrough(client):
    """前挡停录，册上一条空洞，索引仍未提交，后挡另有一条空洞。点撤前挡。"""
    s = _front_with_hole(client)
    front, back, hole, back_hole = s["front"], s["back"], s["hole"], s["back_hole"]
    back_hole_frames = back_hole["frames"]

    assert [h["id"] for h in _holes(client, front)] == [hole["id"]]
    assert [i["state"] for i in _index_rows(client, hole["id"])] == ["未提交"]

    assert _retire(client, front).status_code == 200
    assert _cam(client, FRONT) is None
    assert [h["id"] for h in _holes(client, front)] == [hole["id"]]
    assert [i["state"] for i in _index_rows(client, hole["id"])] == ["未提交"]
    assert _rejected(_push(client, front))
    card = _card_row(client, front)
    if card is not None:
        assert (card["sealed"], card["writing"], card["holes"]) == (0, 0, 0)
    assert [h["frames"] for h in _holes(client, back)] == [back_hole_frames]

    # 有写入中时另试一次：拒绝，段不能同时被收成已封口（用后挡验证，后挡自己的空洞也别动）
    seg_id = _open_writing_segment(back, slot=2)
    before = _segment_row(seg_id)
    assert _retire(client, back).status_code == 409
    assert _retire(client, back).status_code == 409
    assert _segment_row(seg_id) == before
    assert _cam(client, BACK) is not None
    assert [h["frames"] for h in _holes(client, back)] == [back_hole_frames]
