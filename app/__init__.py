from __future__ import annotations

import secrets
from functools import wraps

from flask import Flask, jsonify, make_response, render_template, request

from . import calc
from .store import DuplicateMark, Store, UnknownMark

SESSION_COOKIE = "seam_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False
    store = Store()
    app.extensions["seam_store"] = store

    def session_id() -> str:
        sid = request.cookies.get(SESSION_COOKIE)
        if sid and 16 <= len(sid) <= 64 and sid.isalnum():
            return sid
        return secrets.token_hex(16)

    @app.before_request
    def csrf_guard():
        if request.method not in SAFE_METHODS:
            token = request.headers.get("X-CSRF-Token", "")
            cookie = request.cookies.get("csrf_token", "")
            if not token or not cookie or not secrets.compare_digest(token, cookie):
                return jsonify({"ok": False, "error": "CSRF 校验失败，请刷新页面重试"}), 403
        return None

    def with_session(handler):
        @wraps(handler)
        def wrapper(*args, **kwargs):
            sid = session_id()
            with store.lock:
                state = store.get(sid)
                response, status = handler(state, *args, **kwargs)
            payload = make_response(jsonify(response), status)
            if request.cookies.get(SESSION_COOKIE) != sid:
                payload.set_cookie(
                    SESSION_COOKIE, sid, httponly=True, samesite="Lax", max_age=86400
                )
            return payload

        return wrapper

    def state_response(state, status=200, message=None, **extra):
        snapshot = state.snapshot()
        snapshot.update(extra)
        snapshot["ok"] = status < 400
        if message is not None:
            snapshot["message"] = message
        return snapshot, status

    def json_body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            # 与几何校验错误统一由视图的 ValueError 分支转成 400 响应
            raise ValueError("请求体必须是 JSON 对象")  # noqa: TRY004
        return data

    @app.get("/")
    def index():
        token = request.cookies.get("csrf_token")
        if not token or not (24 <= len(token) <= 64) or not token.isalnum():
            token = secrets.token_hex(24)
            response = make_response(render_template("index.html", csrf_token=token))
            # 双提交 Cookie：前端需读取该值放入请求头，因此不设 HttpOnly；
            # 会话 Cookie 仍为 HttpOnly。
            response.set_cookie(
                "csrf_token", token, samesite="Strict", max_age=86400
            )
            return response
        return make_response(render_template("index.html", csrf_token=token))

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True})

    @app.get("/api/state")
    @with_session
    def get_state(state):
        return state_response(state)

    @app.post("/api/config")
    @with_session
    def set_config(state):
        try:
            data = json_body()
            config = calc.validate_config(data)
        except calc.ValidationError as exc:
            return {
                "ok": False,
                "error": exc.errors[0],
                "errors": exc.errors,
                **state.snapshot(),
            }, 400
        except ValueError as exc:
            return {"ok": False, "error": str(exc), **state.snapshot()}, 400

        previous = state.config
        state.set_config(config)
        alignment = calc.alignment(config)
        if alignment["state"] != "ready":
            message = (
                f"已更新折法，但两侧折后不等长（A {alignment['folded_a']} mm / "
                f"B {alignment['folded_b']} mm）。对位已暂停，"
                f"{len(state.marks)} 个记号保留原位，等两侧等长后再复核。"
            )
        elif previous == config:
            message = "折法未变化。"
        elif not state.marks:
            message = "折法已更新，两侧折后等长，暂无记号需要复核。"
        else:
            redraw = sum(1 for mark in state.marks if mark["status"] != "registered")
            if redraw:
                message = (
                    f"折法已更新，按新折法复核 {len(state.marks)} 个记号："
                    f"{len(state.marks) - redraw} 个仍对得上，{redraw} 个待重画。"
                )
            else:
                message = f"折法已更新，{len(state.marks)} 个记号全部对得上。"
        return state_response(state, message=message)

    @app.post("/api/map")
    @with_session
    def map_position(state):
        alignment = calc.alignment(state.config)
        if alignment["state"] != "ready":
            return {
                "ok": False,
                "error": (
                    f"两侧折后不等长（A {alignment['folded_a']} mm / "
                    f"B {alignment['folded_b']} mm），对位暂停，等长后再对位。"
                ),
                **state.snapshot(),
            }, 409
        try:
            data = json_body()
            side = data.get("side")
            x = data.get("x")
            if side not in ("a", "b"):
                raise calc.PositionError("缝线侧只能是 a 或 b")
            result = calc.map_position(state.config, side, x)
        except calc.PositionError as exc:
            return {"ok": False, "error": str(exc), **state.snapshot()}, 400
        except ValueError as exc:
            return {"ok": False, "error": str(exc), **state.snapshot()}, 400
        return {"ok": True, **result}, 200

    @app.post("/api/marks")
    @with_session
    def add_mark(state):
        if calc.alignment(state.config)["state"] != "ready":
            alignment = calc.alignment(state.config)
            return {
                "ok": False,
                "error": (
                    f"两侧折后不等长（A {alignment['folded_a']} mm / "
                    f"B {alignment['folded_b']} mm），对位暂停，暂不能登记新记号。"
                ),
                **state.snapshot(),
            }, 409
        try:
            data = json_body()
            a_positions, b_positions, walk = calc.validate_mark_positions(
                state.config, data.get("a"), data.get("b")
            )
        except calc.PositionError as exc:
            return {"ok": False, "error": str(exc), **state.snapshot()}, 400
        except ValueError as exc:
            return {"ok": False, "error": str(exc), **state.snapshot()}, 400

        try:
            mark = state.add_mark(a_positions, b_positions, walk)
        except DuplicateMark:
            return {
                "ok": False,
                "error": "该对位置已经登记过记号，无需重复登记。",
                **state.snapshot(),
            }, 409
        return state_response(
            state,
            status=201,
            message=f"已登记记号：两侧走缝距离均为 {walk} mm。",
            mark_id=mark["id"],
        )

    @app.delete("/api/marks/<mark_id>")
    @with_session
    def delete_mark(state, mark_id):
        try:
            state.delete_mark(mark_id)
        except UnknownMark:
            return {"ok": False, "error": "记号不存在", **state.snapshot()}, 404
        return state_response(state, message="记号已删除。")

    @app.post("/api/recheck")
    @with_session
    def recheck(state):
        message = state.recheck()
        status = 409 if calc.alignment(state.config)["state"] != "ready" else 200
        return state_response(state, status=status, message=message)

    @app.post("/api/reset")
    @with_session
    def reset(state):
        state = store.reset(session_id())
        return state_response(state, message="已清空折法与记号，恢复示例数据。")

    @app.errorhandler(404)
    def not_found(_):
        return jsonify({"ok": False, "error": "页面不存在"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_):
        return jsonify({"ok": False, "error": "请求方法不允许"}), 405

    @app.errorhandler(500)
    def server_error(_):
        return jsonify({"ok": False, "error": "服务器内部错误"}), 500

    return app
