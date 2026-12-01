# 折省走缝对位 · 制版助手

做样衣前，制版师要先把折省后能缝在一起的位置标回**展开**的纸样。这个网页
录入两条缝线的长度与各自的省道区间，按整数毫米走缝距离在两块展开纸样之间
对位，并把制版师已经画好的记号登记下来；改省后按新折法复核，对不上的只标
「待重画」，记号本身留在原位。

## 启动

```bash
docker compose up --build
```

打开 <http://localhost:8000>。健康检查：`GET /healthz`。

本地不装 Docker 时：

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.main      # http://localhost:8000
```

测试：

```bash
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q
```

## 走缝规则

- 两条缝线各有长度（mm）和至多 3 段互不重叠、彼此分开的省道区间。
- 一切尺寸都是**从起缝点沿同一缝合方向**量取的整数毫米。
- 折省后，一段省道 `[start, end)` 的两端并到同一点：走缝距离为
  `start − 起缝点到该省道的累计省宽`。
- 省道内部不参与走缝，因此不可点选、不可登记。
- 点到（或键盘走到）某个展开位置时，对侧标出**同一走缝距离**的原位；
  若该走缝距离正落在对侧的折点上，就对侧省道的两个端位都标出来。
- 一对记号登记的前提是两侧每个端点都落在同一走缝距离上。

计算全部在 `app/calc.py` 中，是纯函数，与 Flask 无关，便于单独测试。

## 改省后复核

- 记号只保存展开原位（`a`、`b` 两个坐标数组）。
- 更新折法后，只要两侧折后等长，立即按新折法重新评估每个记号：
  位置不移动，`status` 变成 `registered`（对得上）或 `redraw`（待重画），
  并给出原因（例如「走缝距离不一致（A 36 mm，B 36/42 mm）」
  、「位置落入省道内部」）。
- 两侧折后**不等长**时：对位暂停（点标尺与登记按钮都不可用），
  记号保留且冻结上次评估结果（`paused: true`），复核接口返回 409 并提示
  等长后再复核。恢复等长后再复核即可。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/state` | 折法、两侧折后长度、记号与评估结果 |
| POST | `/api/config` | 校验并保存折法，随即复核记号 |
| POST | `/api/map` | 把一侧展开原位映射到对侧的同一走缝距离 |
| POST | `/api/marks` | 登记一对位置（两端点） |
| DELETE | `/api/marks/<id>` | 删除记号 |
| POST | `/api/recheck` | 按当前折法复核；不等长时 409 |
| POST | `/api/reset` | 清空折法与记号，恢复示例 |

所有写操作要求 `X-CSRF-Token` 请求头与 `csrf_token` Cookie 双提交一致；
会话 Cookie 为 `HttpOnly`。输入校验错误逐条返回在 `errors` 数组中。

## 状态保存

折法与记号按会话保存在**进程内存**中（`app/store.py`），Cookie 里只有随机
会话 ID。因此：

- 容器固定为 **1 个 gunicorn worker**（`--threads 8`），多 worker 会让不同请求
  落到不同内存。
- 占位实现，最多 200 个会话、24 小时过期；重启容器即清空。
- 多用户/持久化部署需换成 Redis 或数据库。

## 目录

```
app/calc.py            走缝与省道几何（纯函数）
app/store.py           会话状态、记号复核
app/__init__.py        Flask 应用、路由、CSRF
app/templates/         页面
app/static/            前端样式与交互
tests/test_app.py      几何、校验、HTTP 回归测试
Dockerfile, docker-compose.yml
```
