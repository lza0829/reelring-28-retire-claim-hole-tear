from __future__ import annotations
import os
import sys
import tempfile
from pathlib import Path

# 每次跑测试用独立的库，不碰 data/reelring.db
_TMP = Path(tempfile.mkdtemp(prefix="reelring-retire-"))
os.environ["REELRING_DB"] = str(_TMP / "reelring.db")

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import DB_PATH  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402


def _wipe_db() -> None:
    for p in (DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


@pytest.fixture()
def client():
    """空库 + 种子数据，返回 HTTP 客户端。"""
    _wipe_db()
    seed_if_empty()
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def restarted_client(client):
    """模拟进程重启：同一份库文件，重新拉起应用（不重置数据）。"""
    from app.main import app

    with TestClient(app) as c:
        yield c
