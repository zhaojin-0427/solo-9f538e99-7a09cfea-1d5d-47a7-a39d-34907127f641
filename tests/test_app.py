"""折省走缝计算与接口的回归测试。"""

import pytest

from app import calc, create_app

# ---------- 纯几何 ----------


def side(length, *darts):
    return {"length": length, "darts": [{"start": s, "end": e} for s, e in darts]}


def test_walk_of_flat_accounts_for_darts_before_position():
    s = side(120, (40, 46))
    assert calc.walk_of_flat(s, 0) == 0
    assert calc.walk_of_flat(s, 39) == 39
    assert calc.walk_of_flat(s, 40) == 40
    assert calc.walk_of_flat(s, 46) == 40  # 折点：两端并到同一点
    assert calc.walk_of_flat(s, 50) == 44
    assert calc.walk_of_flat(s, 120) == 114


def test_inside_dart_has_no_walk():
    s = side(120, (40, 46))
    for x in (41, 43, 45):
        assert calc.walk_of_flat(s, x) is None
        assert calc.is_inside_dart(s, x)
    assert calc.walk_of_flat(s, 121) is None


def test_multiple_darts_accumulate():
    s = side(100, (10, 14), (50, 53))
    assert calc.folded_length(s) == 93
    assert calc.fold_points(s) == [
        {"walk": 10, "start": 10, "end": 14},
        {"walk": 46, "start": 50, "end": 53},
    ]
    assert calc.walk_of_flat(s, 0) == 0
    assert calc.walk_of_flat(s, 14) == 10
    assert calc.walk_of_flat(s, 49) == 45
    assert calc.walk_of_flat(s, 53) == 46
    assert calc.walk_of_flat(s, 100) == 93


def test_flat_positions_for_walk_returns_two_ends_at_fold():
    s = side(120, (40, 46))
    assert calc.flat_positions_for_walk(s, 39) == [{"x": 39, "kind": "plain"}]
    assert calc.flat_positions_for_walk(s, 40) == [
        {"x": 40, "kind": "fold_start"},
        {"x": 46, "kind": "fold_end"},
    ]
    assert calc.flat_positions_for_walk(s, 44) == [{"x": 50, "kind": "plain"}]
    assert calc.flat_positions_for_walk(s, 114) == [{"x": 120, "kind": "plain"}]
    assert calc.flat_positions_for_walk(s, 115) == []


def test_map_position_marks_both_ends_at_fold():
    config = {
        "side_a": side(120, (40, 46)),
        "side_b": side(120, (40, 46)),
    }
    result = calc.map_position(config, "a", 40)
    assert result["source"] == {"side": "a", "x": 40, "walk": 40}
    assert result["target"]["fold"] is True
    assert [p["x"] for p in result["target"]["points"]] == [40, 46]
    assert [p["kind"] for p in result["target"]["points"]] == [
        "fold_start",
        "fold_end",
    ]

    plain_config = {
        "side_a": side(120, (40, 46)),
        "side_b": side(120, (60, 66)),
    }
    plain = calc.map_position(plain_config, "b", 70)
    assert plain["source"]["walk"] == 64
    assert plain["target"]["points"] == [
        {"x": 70, "kind": "plain", "label": "原位"}
    ]


def test_map_position_rejects_inside_dart():
    config = {
        "side_a": side(120, (40, 46)),
        "side_b": side(120, (60, 66)),
    }
    with pytest.raises(calc.PositionError, match="省道内部"):
        calc.map_position(config, "a", 43)
    with pytest.raises(calc.PositionError, match="范围内"):
        calc.map_position(config, "a", 500)


# ---------- 校验 ----------


def valid_raw():
    return {
        "side_a": {"length": 120, "darts": [{"start": 40, "end": 46}]},
        "side_b": {"length": 120, "darts": [{"start": 60, "end": 66}]},
    }


def symmetric_raw():
    """两侧省道同样落在 40–46 mm，便于验证折点两端。"""

    return {
        "side_a": {"length": 120, "darts": [{"start": 40, "end": 46}]},
        "side_b": {"length": 120, "darts": [{"start": 40, "end": 46}]},
    }


def test_validate_accepts_and_normalizes_order():
    raw = valid_raw()
    raw["side_a"]["darts"] = [
        {"start": 80, "end": 84},
        {"start": 40, "end": 46},
    ]
    config = calc.validate_config(raw)
    assert [d["start"] for d in config["side_a"]["darts"]] == [40, 80]


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (lambda r: r["side_a"].update(darts=[{"start": 40, "end": 40}]), "终点必须大于起点"),
        (lambda r: r["side_a"].update(darts=[{"start": 120, "end": 130}]), "范围内"),
        (lambda r: r["side_a"].update(darts=[{"start": 40, "end": 50}, {"start": 50, "end": 60}]), "至少间隔"),
        (lambda r: r["side_a"].update(darts=[{"start": 10, "end": 20}, {"start": 30, "end": 40}, {"start": 50, "end": 60}, {"start": 70, "end": 80}]), "最多"),
        (lambda r: r["side_a"].update(length="120"), "整数"),
        (lambda r: r["side_a"].update(length=0), "至少"),
        (lambda r: r["side_a"].update(darts=[{"start": 0, "end": 120}]), "折后至少保留"),
        (lambda r: r["side_a"].update(darts="nope"), "数组"),
    ],
)
def test_validate_rejects(mutate, needle):
    raw = valid_raw()
    mutate(raw)
    with pytest.raises(calc.ValidationError) as excinfo:
        calc.validate_config(raw)
    assert any(needle in message for message in excinfo.value.errors)


def test_validate_rejects_three_darts_overlapping():
    raw = valid_raw()
    raw["side_b"]["darts"] = [
        {"start": 10, "end": 14},
        {"start": 14, "end": 18},
        {"start": 18, "end": 22},
    ]
    with pytest.raises(calc.ValidationError):
        calc.validate_config(raw)


# ---------- HTTP ----------


@pytest.fixture()
def client():
    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as client:
        client.get("/")
        yield client


def csrf(client):
    return client.get_cookie("csrf_token").value


def post(client, url, body=None, **kwargs):
    return client.post(
        url,
        json=body if body is not None else {},
        headers={"X-CSRF-Token": csrf(client)},
        **kwargs,
    )


def test_csrf_required(client):
    response = client.post("/api/config", json=valid_raw())
    assert response.status_code == 403
    assert response.get_json()["ok"] is False


def test_health(client):
    assert client.get("/healthz").get_json() == {"ok": True}


def test_state_shape(client):
    data = client.get("/api/state").get_json()
    assert data["alignment"] == {
        "state": "ready",
        "folded_a": 114,
        "folded_b": 114,
        "difference": 0,
    }
    assert data["sides"]["a"]["fold_points"] == [
        {"walk": 40, "start": 40, "end": 46}
    ]
    assert data["marks"] == []
    assert set(data["config"]) == {"side_a", "side_b"}


def test_config_roundtrip_and_map(client):
    response = post(client, "/api/config", valid_raw())
    assert response.status_code == 200, response.get_json()
    data = post(client, "/api/map", {"side": "a", "x": 40}).get_json()
    assert data["ok"] is True
    assert data["target"]["fold"] is False
    assert data["target"]["points"] == [{"x": 40, "kind": "plain", "label": "原位"}]

    post(client, "/api/config", symmetric_raw())
    folded = post(client, "/api/map", {"side": "a", "x": 40}).get_json()
    assert folded["target"]["fold"] is True
    assert [p["x"] for p in folded["target"]["points"]] == [40, 46]

    bad = post(client, "/api/map", {"side": "a", "x": 43})
    assert bad.status_code == 400
    assert "省道内部" in bad.get_json()["error"]


def test_register_mark_at_fold_stores_both_ends(client):
    post(client, "/api/config", symmetric_raw())
    response = post(client, "/api/marks", {"a": [40], "b": [40, 46]})
    assert response.status_code == 201, response.get_json()
    data = response.get_json()
    assert data["marks"][0]["status"] == "registered"
    assert data["marks"][0]["a"] == [40]
    assert data["marks"][0]["b"] == [40, 46]
    assert data["marks"][0]["walk"] == 40


def test_register_rejects_mismatched_walk(client):
    post(client, "/api/config", valid_raw())
    response = post(client, "/api/marks", {"a": [39], "b": [40]})
    assert response.status_code == 400
    assert "走缝距离不一致" in response.get_json()["error"]


def test_register_rejects_inside_dart(client):
    post(client, "/api/config", symmetric_raw())
    response = post(client, "/api/marks", {"a": [43], "b": [40, 46]})
    assert response.status_code == 400
    assert "省道内部" in response.get_json()["error"]


def test_register_rejects_duplicate_mark(client):
    post(client, "/api/config", valid_raw())
    first = post(client, "/api/marks", {"a": [10], "b": [10]})
    assert first.status_code == 201
    again = post(client, "/api/marks", {"a": [10], "b": [10]})
    assert again.status_code == 409
    assert "已经登记过" in again.get_json()["error"]
    assert len(again.get_json()["marks"]) == 1


def test_config_accepts_flat_body_and_reset(client):
    response = post(client, "/api/config", valid_raw())  # 兼容扁平请求体
    assert response.status_code == 200
    assert response.get_json()["config"]["side_a"]["length"] == 120
    post(client, "/api/marks", {"a": [10], "b": [10]})
    reset = post(client, "/api/reset")
    assert reset.status_code == 200
    assert reset.get_json()["marks"] == []


def test_register_rejects_more_than_two_positions(client):
    post(client, "/api/config", symmetric_raw())
    response = post(client, "/api/marks", {"a": [10], "b": [10, 20, 30]})
    assert response.status_code == 400


def test_mark_persists_after_recheck_and_marks_redraw(client):
    post(client, "/api/config", symmetric_raw())
    post(client, "/api/marks", {"a": [40], "b": [40, 46]})

    # 改省：两侧省道都放宽到 8 mm，记号原位不变，但 B 端位不再同距
    changed = symmetric_raw()
    changed["side_a"]["darts"] = [{"start": 40, "end": 48}]
    changed["side_b"]["darts"] = [{"start": 40, "end": 48}]
    response = post(client, "/api/config", changed)
    data = response.get_json()
    assert response.status_code == 200
    mark = data["marks"][0]
    assert mark["a"] == [40] and mark["b"] == [40, 46]  # 原位未动
    assert mark["status"] == "redraw"
    assert data["alignment"]["state"] == "ready"


def test_mark_matching_after_change_stays_registered(client):
    post(client, "/api/config", valid_raw())
    post(client, "/api/marks", {"a": [10], "b": [10]})

    # 改省但该处走缝距离不变：省道移到记号之后
    changed = valid_raw()
    changed["side_a"]["darts"] = [{"start": 20, "end": 26}]
    changed["side_b"]["darts"] = [{"start": 30, "end": 36}]
    data = post(client, "/api/config", changed).get_json()
    assert data["marks"][0]["status"] == "registered"
    assert data["marks"][0]["a"] == [10]
    assert data["marks"][0]["b"] == [10]


def test_unequal_folds_pause_and_preserve_marks(client):
    post(client, "/api/config", symmetric_raw())
    post(client, "/api/marks", {"a": [40], "b": [40, 46]})

    paused_config = symmetric_raw()
    paused_config["side_a"]["darts"] = [{"start": 40, "end": 47}]  # 7 mm
    response = post(client, "/api/config", paused_config)
    data = response.get_json()
    assert response.status_code == 200
    assert data["alignment"]["state"] == "paused"
    assert data["alignment"]["difference"] == 1
    assert len(data["marks"]) == 1
    assert data["marks"][0]["paused"] is True

    # 暂停期间不能登记新记号，也不能复核改写状态
    blocked = post(client, "/api/marks", {"a": [10], "b": [10]})
    assert blocked.status_code == 409
    blocked_map = post(client, "/api/map", {"side": "a", "x": 10})
    assert blocked_map.status_code == 409

    recheck = post(client, "/api/recheck")
    assert recheck.status_code == 409
    assert recheck.get_json()["marks"][0]["status"] == "registered"  # 未改写

    # 恢复等长后复核，红标按新折法得出
    fixed = symmetric_raw()
    fixed["side_a"]["darts"] = [{"start": 40, "end": 47}]
    fixed["side_b"]["darts"] = [{"start": 40, "end": 47}]
    post(client, "/api/config", fixed)
    recheck = post(client, "/api/recheck")
    data = recheck.get_json()
    assert recheck.status_code == 200
    assert data["alignment"]["state"] == "ready"
    assert data["marks"][0]["status"] == "redraw"
    assert data["marks"][0]["a"] == [40]
    assert data["marks"][0]["b"] == [40, 46]


def test_paused_marks_keep_previous_status_until_recheck(client):
    post(client, "/api/config", symmetric_raw())
    post(client, "/api/marks", {"a": [10], "b": [10]})
    paused = symmetric_raw()
    paused["side_b"]["darts"] = [{"start": 40, "end": 47}]
    data = post(client, "/api/config", paused).get_json()
    assert data["alignment"]["state"] == "paused"
    assert data["marks"][0]["status"] == "registered"
    assert data["marks"][0]["paused"] is True


def test_delete_mark(client):
    post(client, "/api/config", valid_raw())
    mark_id = post(client, "/api/marks", {"a": [10], "b": [10]}).get_json()["marks"][0]["id"]
    response = client.delete(
        f"/api/marks/{mark_id}", headers={"X-CSRF-Token": csrf(client)}
    )
    assert response.status_code == 200
    assert response.get_json()["marks"] == []

    missing = client.delete(
        "/api/marks/nope", headers={"X-CSRF-Token": csrf(client)}
    )
    assert missing.status_code == 404


# ---------- 记号版本号（前端图钉索引缓存依据） ----------


def test_marks_revision_tracks_mark_changes(client):
    assert client.get("/api/state").get_json()["marks_revision"] == 0

    # 对位查询不触碰记号
    post(client, "/api/config", valid_raw())
    rev_after_config = client.get("/api/state").get_json()["marks_revision"]
    post(client, "/api/map", {"side": "a", "x": 10})
    assert client.get("/api/state").get_json()["marks_revision"] == rev_after_config

    # 登记、删除都会推进版本号
    post(client, "/api/marks", {"a": [10], "b": [10]})
    rev_after_add = client.get("/api/state").get_json()["marks_revision"]
    assert rev_after_add > rev_after_config
    mark_id = client.get("/api/state").get_json()["marks"][0]["id"]
    client.delete(f"/api/marks/{mark_id}", headers={"X-CSRF-Token": csrf(client)})
    assert client.get("/api/state").get_json()["marks_revision"] > rev_after_add


def test_marks_revision_advances_on_recheck_but_not_while_paused(client):
    post(client, "/api/config", symmetric_raw())
    post(client, "/api/marks", {"a": [40], "b": [40, 46]})
    rev0 = client.get("/api/state").get_json()["marks_revision"]

    # 等长复核：重新评估记号，版本号推进
    post(client, "/api/recheck")
    rev1 = client.get("/api/state").get_json()["marks_revision"]
    assert rev1 > rev0

    # 不等长：评估冻结，记号内容不变，版本号不动
    paused = symmetric_raw()
    paused["side_a"]["darts"] = [{"start": 40, "end": 47}]
    post(client, "/api/config", paused)
    rev2 = client.get("/api/state").get_json()["marks_revision"]
    assert rev2 == rev1

    # 暂停中复核被拒绝，版本号仍不动
    response = post(client, "/api/recheck")
    assert response.status_code == 409
    assert client.get("/api/state").get_json()["marks_revision"] == rev2


def test_sessions_are_isolated(client):
    post(client, "/api/config", valid_raw())
    post(client, "/api/marks", {"a": [10], "b": [10]})
    other = create_app().test_client()
    other.get("/")
    assert other.get("/api/state").get_json()["marks"] == []
