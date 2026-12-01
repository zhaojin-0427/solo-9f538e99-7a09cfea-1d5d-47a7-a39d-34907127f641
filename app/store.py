"""按制版师会话保存折法配置与已登记记号。

记号只存展开原位（纸样上的实际位置），改省后按新折法重新评估，
不移动、不删除；折后不等长时冻结评估结果（保留记号）。
"""

from __future__ import annotations

import copy
import secrets
import threading
import time

from . import calc

DEFAULT_CONFIG: dict = {
    "side_a": {
        "length": 120,
        "darts": [{"start": 40, "end": 46}],
    },
    "side_b": {
        "length": 120,
        "darts": [{"start": 60, "end": 66}],
    },
}

MAX_SESSIONS = 200
SESSION_TTL_SECONDS = 24 * 60 * 60


class UnknownMark(KeyError):
    pass


class DuplicateMark(ValueError):
    def __init__(self, mark_id: str) -> None:
        self.mark_id = mark_id
        super().__init__("该对位置已经登记过记号")


class SessionState:
    def __init__(self) -> None:
        self.config: dict = copy.deepcopy(DEFAULT_CONFIG)
        self.marks: list[dict] = []
        self.revision = 0
        # 记号内容（列表或评估结果）每次变化时递增；前端据此缓存记号索引，
        # 记号没变时重画标尺（调窗宽、点选）不必再逐条遍历全部记号。
        self.marks_revision = 0
        self.last_seen = time.time()

    def evaluate_marks(self) -> None:
        for mark in self.marks:
            result = calc.evaluate_mark(self.config, mark["a"], mark["b"])
            mark["status"] = result["status"]
            mark["reason"] = result["reason"]
            mark["walk"] = result["walk"]
        self.marks_revision += 1

    def snapshot(self) -> dict:
        alignment = calc.alignment(self.config)
        paused = alignment["state"] != "ready"
        marks = []
        for mark in self.marks:
            marks.append(
                {
                    "id": mark["id"],
                    "a": list(mark["a"]),
                    "b": list(mark["b"]),
                    "walk": mark["walk"],
                    "status": mark["status"],
                    "reason": mark["reason"],
                    "paused": paused,
                    "created_at": mark["created_at"],
                }
            )
        return {
            "config": copy.deepcopy(self.config),
            "sides": {
                "a": calc.enrich_side(self.config["side_a"]),
                "b": calc.enrich_side(self.config["side_b"]),
            },
            "alignment": alignment,
            "marks": marks,
            "marks_revision": self.marks_revision,
            "revision": self.revision,
        }

    def set_config(self, config: dict) -> None:
        self.config = config
        self.revision += 1
        if calc.alignment(config)["state"] == "ready":
            self.evaluate_marks()

    def add_mark(self, a: list[int], b: list[int], walk: int) -> dict:
        for existing in self.marks:
            if existing["a"] == list(a) and existing["b"] == list(b):
                raise DuplicateMark(existing["id"])
        mark = {
            "id": secrets.token_hex(6),
            "a": list(a),
            "b": list(b),
            "walk": walk,
            "status": "registered",
            "reason": f"同一走缝距离 {walk} mm",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self.marks.append(mark)
        self.marks_revision += 1
        return mark

    def delete_mark(self, mark_id: str) -> None:
        for index, mark in enumerate(self.marks):
            if mark["id"] == mark_id:
                del self.marks[index]
                self.marks_revision += 1
                return
        raise UnknownMark(mark_id)

    def recheck(self) -> str:
        alignment = calc.alignment(self.config)
        if alignment["state"] != "ready":
            return (
                f"两侧折后不等长（A {alignment['folded_a']} mm / "
                f"B {alignment['folded_b']} mm，相差 {alignment['difference']} mm），"
                "对位暂停，记号保留；等长后再复核。"
            )
        self.evaluate_marks()
        redraw = sum(1 for mark in self.marks if mark["status"] != "registered")
        if not self.marks:
            return "两侧折后等长，尚无可复核的记号。"
        if redraw:
            return f"已复核 {len(self.marks)} 个记号，其中 {redraw} 个需重画。"
        return f"已复核 {len(self.marks)} 个记号，全部对得上。"


class Store:
    """进程内会话表；同一进程内所有读写由同一把可重入锁串行化。

    会话保存在内存中，因此容器必须以单 worker 运行（见 docker-compose.yml）。
    """

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self.lock = threading.RLock()

    def get(self, sid: str) -> SessionState:
        now = time.time()
        with self.lock:
            self._prune(now)
            state = self._sessions.get(sid)
            if state is None:
                state = SessionState()
                self._sessions[sid] = state
            state.last_seen = now
            return state

    def reset(self, sid: str) -> SessionState:
        with self.lock:
            state = SessionState()
            self._sessions[sid] = state
            return state

    def _prune(self, now: float) -> None:
        expired = [
            sid
            for sid, state in self._sessions.items()
            if now - state.last_seen > SESSION_TTL_SECONDS
        ]
        for sid in expired:
            del self._sessions[sid]
        if len(self._sessions) > MAX_SESSIONS:
            ordered = sorted(self._sessions.items(), key=lambda item: item[1].last_seen)
            for sid, _ in ordered[: len(self._sessions) - MAX_SESSIONS]:
                del self._sessions[sid]
