"use strict";

const MAX_DARTS = 3;

const state = {
  data: null,          // 服务器快照
  selected: null,      // { side: "a"|"b", x: number, walk: number }
  mapping: null,       // /api/map 的结果
  pendingConfig: null,
  // 放大窗口：{ radius: 正整数（两侧各看的走缝毫米）, anchor: { side, x } }
  // anchor 是放大时点中的展开原位；窗口 = walk(anchor) ± radius，截到 [0, 折后长]。
  zoom: null,
  markIndexCache: null, // { rev, a: [{x, mark}...], b: [...] } 按展开原位排序
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key.startsWith("data-")) node.setAttribute(key, value);
    else node.setAttribute(key, value);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

function csrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (meta && meta.content) return meta.content;
  const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function api(path, options = {}) {
  const init = { method: options.method || "GET", headers: {}, credentials: "same-origin" };
  if (init.method !== "GET") {
    init.headers["Content-Type"] = "application/json";
    init.headers["X-CSRF-Token"] = csrfToken();
  }
  if (options.body !== undefined) init.body = JSON.stringify(options.body);
  const response = await fetch(path, init);
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = { ok: false, error: `服务器返回异常（HTTP ${response.status}）` };
  }
  if (payload && payload.config && payload.sides && payload.alignment) {
    // 大多数接口都会带上完整快照，顺手同步
    applySnapshot(payload);
  }
  return { ok: response.ok && payload.ok !== false, status: response.status, data: payload };
}

let toastTimer = null;
function toast(message, isError = false) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.toggle("error", isError);
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 3800);
}

function showErrors(selector, messages) {
  const list = $(selector);
  list.textContent = "";
  for (const message of [].concat(messages || [])) {
    list.appendChild(el("li", { text: message }));
  }
}

// ---------- 快照渲染 ----------

function applySnapshot(data) {
  const revisionChanged = state.data && state.data.revision !== data.revision;
  state.data = data;
  if (revisionChanged) {
    // 折法变了，旧的选中位置/映射已失效
    state.selected = null;
    state.mapping = null;
    if (state.zoom && !zoomAnchorValid(data, state.zoom.anchor)) {
      // 改省后：放大时点中的展开原位落入省道内部、越界，
      // 或两侧折后不等长 —— 回到整尺；否则保留 anchor 按新折法重新定窗。
      state.zoom = null;
      toast("折法已变，放大时的选中原位失效或两侧不等长，已切回整尺。", true);
    }
  }
  renderConfig();
  renderRulers();
  renderMapping();
  renderMarks();
  renderAlignment();
  updateRegisterButton();
}

// ---------- 放大窗口的几何（与 app/calc.py 同规则的纯函数） ----------

function sideDataFor(side) {
  return state.data.sides[side];
}

// 展开原位 x 的折后走缝距离；省道内部或越界返回 null。
function walkOfFlat(sideData, x) {
  if (!Number.isInteger(x) || x < 0 || x > sideData.length) return null;
  let consumed = 0;
  for (const dart of sideData.darts) {
    if (x < dart.start) return x - consumed;
    if (x === dart.start) return dart.start - consumed;
    if (x < dart.end) return null;
    consumed += dart.end - dart.start;
    if (x === dart.end) return x - consumed;
  }
  return x - consumed;
}

// 折后走缝距离对应的展开原位数组：普通位置 1 个，折点处为省道两端 2 个。
function flatRangeForWalk(sideData, walk) {
  if (!Number.isInteger(walk) || walk < 0 || walk > sideData.folded_length) return [];
  let consumed = 0;
  for (const dart of sideData.darts) {
    const foldWalk = dart.start - consumed;
    if (walk < foldWalk) return [walk + consumed];
    if (walk === foldWalk) return [dart.start, dart.end];
    consumed += dart.end - dart.start;
  }
  return [walk + consumed];
}

function zoomAnchorValid(data, anchor) {
  if (data.alignment.state !== "ready") return false;
  return walkOfFlat(data.sides[anchor.side], anchor.x) !== null;
}

// 当前走缝窗口 { lo, hi }（已截到起止缝点）；整尺时返回 null。
function currentWindow() {
  if (!state.zoom || !state.data) return null;
  if (!zoomAnchorValid(state.data, state.zoom.anchor)) return null;
  const walk = walkOfFlat(sideDataFor(state.zoom.anchor.side), state.zoom.anchor.x);
  const folded = state.data.alignment.folded_a; // ready 时两侧折后等长
  const radius = state.zoom.radius;
  return { lo: Math.max(0, walk - radius), hi: Math.min(folded, walk + radius) };
}

// 该侧当前可见的展开原位区间。窗口边缘落在折点时，反解数组含省道两端，
// 因此两个端位都在窗内、看得见也选得到。
function visibleRange(side) {
  const sideData = sideDataFor(side);
  const win = currentWindow();
  if (!win) return { lo: 0, hi: sideData.length };
  const loPoints = flatRangeForWalk(sideData, win.lo);
  const hiPoints = flatRangeForWalk(sideData, win.hi);
  return { lo: loPoints[0], hi: hiPoints[hiPoints.length - 1] };
}

function renderAlignment() {
  const box = $("#alignment-status");
  const { alignment } = state.data;
  box.textContent = alignment.state === "ready"
    ? `折后等长：A ${alignment.folded_a} mm = B ${alignment.folded_b} mm`
    : `对位暂停：A ${alignment.folded_a} mm / B ${alignment.folded_b} mm，相差 ${alignment.difference} mm`;
  box.classList.toggle("ready", alignment.state === "ready");
  box.classList.toggle("paused", alignment.state !== "ready");
}

function configFromForm() {
  const readInt = (value) => {
    if (value === null || value === undefined || String(value).trim() === "") return null;
    const n = Number(value);
    return Number.isInteger(n) ? n : NaN;
  };
  const buildSide = (side) => {
    const length = readInt($(`#length-${side}`).value);
    const darts = [];
    for (const row of $$(`#darts-${side} .dart-row`)) {
      const start = readInt(row.querySelector(".dart-start").value);
      const end = readInt(row.querySelector(".dart-end").value);
      if (start === null && end === null) continue;
      darts.push({ start, end });
    }
    return { length, darts };
  };
  return { side_a: buildSide("a"), side_b: buildSide("b") };
}

function renderConfig() {
  const { config } = state.data;
  if (state.pendingConfig) return; // 用户正在编辑，不覆盖
  for (const side of ["a", "b"]) {
    const input = $(`#length-${side}`);
    if (document.activeElement !== input) input.value = config[`side_${side}`].length;
    renderDartRows(side, config[`side_${side}`].darts);
  }
}

function renderDartRows(side, darts) {
  const host = $(`#darts-${side}`);
  const focused = document.activeElement;
  const focusInfo = focused && host.contains(focused)
    ? { cls: focused.className, idx: [...host.querySelectorAll("input")].indexOf(focused) }
    : null;
  host.textContent = "";
  if (!darts.length) {
    host.appendChild(el("p", { class: "darts-empty", text: "无省道" }));
  }
  darts.forEach((dart, index) => {
    const row = el("div", { class: "dart-row" }, [
      el("span", { text: `省${index + 1}` }),
      el("input", {
        type: "number", class: "dart-start", step: "1",
        value: dart.start ?? "", placeholder: "起", "aria-label": `省${index + 1}起点 mm`,
      }),
      el("span", { text: "→" }),
      el("input", {
        type: "number", class: "dart-end", step: "1",
        value: dart.end ?? "", placeholder: "终", "aria-label": `省${index + 1}终点 mm`,
      }),
      el("button", {
        type: "button", class: "remove", text: "✕",
        "aria-label": `删除省${index + 1}`, "data-index": String(index),
      }),
    ]);
    host.appendChild(row);
  });
  if (focusInfo && focusInfo.idx >= 0) {
    const inputs = [...host.querySelectorAll("input")];
    inputs[Math.min(focusInfo.idx, inputs.length - 1)]?.focus();
  }
  host.querySelectorAll(".remove").forEach((button) => {
    button.addEventListener("click", () => {
      state.pendingConfig = true;
      const sideDarts = collectDarts(side);
      sideDarts.splice(Number(button.dataset.index), 1);
      renderDartRows(side, sideDarts);
      markPending();
    });
  });
  host.querySelectorAll("input").forEach((input) => {
    input.addEventListener("input", () => {
      state.pendingConfig = true;
      markPending();
    });
  });
}

function collectDarts(side) {
  const result = [];
  for (const row of $$(`#darts-${side} .dart-row`)) {
    const s = row.querySelector(".dart-start").value;
    const e = row.querySelector(".dart-end").value;
    result.push({
      start: s === "" ? null : Number(s),
      end: e === "" ? null : Number(e),
    });
  }
  return result;
}

function markPending() {
  $("#apply-config").textContent = "更新折法并复核 • 有未提交修改";
}

// ---------- 标尺 ----------

// 记号索引：记号没变（marks_revision 不变）时复用，
// 调窗宽、点选重画标尺都不必再逐条遍历全部记号。
function markIndex() {
  const rev = state.data.marks_revision;
  const cache = state.markIndexCache;
  if (cache && cache.rev === rev) return cache;
  const a = [];
  const b = [];
  for (const mark of state.data.marks) {
    for (const x of mark.a) a.push({ x, mark });
    for (const x of mark.b) b.push({ x, mark });
  }
  a.sort((p, q) => p.x - q.x);
  b.sort((p, q) => p.x - q.x);
  state.markIndexCache = { rev, a, b };
  return state.markIndexCache;
}

// 二分取该侧展开原位落在 [lo, hi] 内的记号端点。待重画记号同样
// 按该侧自己的展开原位判断，与走缝距离无关。
function markPinsInRange(side, lo, hi) {
  const arr = markIndex()[side];
  let first = 0;
  let last = arr.length;
  while (first < last) {
    const mid = (first + last) >> 1;
    if (arr[mid].x < lo) first = mid + 1;
    else last = mid;
  }
  const out = [];
  for (let i = first; i < arr.length && arr[i].x <= hi; i += 1) out.push(arr[i]);
  return out;
}

function renderRulers() {
  const { sides, alignment } = state.data;
  const paused = alignment.state !== "ready";
  const win = currentWindow();
  for (const side of ["a", "b"]) {
    const data = sides[side];
    const range = visibleRange(side);
    const span = Math.max(1, range.hi - range.lo);
    const pct = (x) => Math.max(0, Math.min(100, ((x - range.lo) / span) * 100));
    const ruler = $(`#ruler-${side}`);
    ruler.classList.toggle("paused", paused);
    ruler.classList.toggle("zoomed", Boolean(win));
    ruler.textContent = "";

    ruler.appendChild(el("div", { class: "seam-line" }));

    for (const dart of data.darts) {
      // 窗口端点由有效走缝距离反解，不会切进省道内部：省道要么整段在窗内、
      // 要么整段在窗外；这里仍按窗裁剪一次作保险。
      if (dart.end < range.lo || dart.start > range.hi) continue;
      const dLo = Math.max(dart.start, range.lo);
      const dHi = Math.min(dart.end, range.hi);
      const zone = el("div", {
        class: "dart-zone",
        style: `left:${pct(dLo)}%; width:${pct(dHi) - pct(dLo)}%`,
        "data-label": `${dart.start}–${dart.end}`,
      });
      ruler.appendChild(zone);
    }
    for (const fold of data.fold_points) {
      // 展开标尺上省道两端即折点两端；折后它们并在同一走缝位置。
      for (const x of [fold.start, fold.end]) {
        if (x < range.lo || x > range.hi) continue;
        ruler.appendChild(el("div", {
          class: "fold-pin",
          style: `left:${pct(x)}%`,
          title: `折点：原位 ${fold.start} / ${fold.end} mm → 折后 ${fold.walk} mm`,
        }));
      }
    }

    // 已登记记号（不含当前选中）：只为窗内原位生成图钉节点，
    // 待重画记号也按该侧展开原位判断。
    for (const { x, mark } of markPinsInRange(side, range.lo, range.hi)) {
      const pin = el("div", {
        class: `pin mark ${mark.status === "redraw" ? "redraw" : ""} ${paused ? "dim" : ""}`,
        style: `left:${pct(x)}%`,
        title: `记号 ${mark.id.slice(0, 4)}：${x} mm`,
      });
      ruler.appendChild(pin);
    }

    const selectedHere = state.selected && state.selected.side === side;
    const targets = [];
    if (state.mapping && state.mapping.target.side === side) {
      for (const point of state.mapping.target.points) targets.push(point);
    }

    if (selectedHere && state.selected.x >= range.lo && state.selected.x <= range.hi) {
      ruler.appendChild(el("div", {
        class: "pin source",
        style: `left:${pct(state.selected.x)}%`,
      }));
      const label = el("div", {
        class: "pin-label",
        style: `left:${pct(state.selected.x)}%`,
        text: `${state.selected.x} mm`,
      });
      ruler.appendChild(label);
    }
    targets.forEach((point, index) => {
      if (point.x < range.lo || point.x > range.hi) return;
      ruler.appendChild(el("div", {
        class: `pin target ${point.kind}`,
        style: `left:${pct(point.x)}%`,
        title: `${point.label}：${point.x} mm`,
      }));
      // 折点两端相隔很近，标签上下错开避免重叠
      const bottom = targets.length > 1 ? (index === 0 ? 40 : 6) : 12;
      ruler.appendChild(el("div", {
        class: "pin-label",
        style: `left:${pct(point.x)}%; bottom:${bottom}px`,
        text: `${point.x} mm · ${point.label}`,
      }));
    });

    renderTicks(side, range.lo, range.hi, pct);
    // 键盘光标保持在可见窗内
    const cursor = Number(ruler.dataset.cursor ?? NaN);
    if (!(cursor >= range.lo && cursor <= range.hi)) {
      ruler.dataset.cursor = String(Math.round((range.lo + range.hi) / 2));
    }
    $(`#meta-${side}`).textContent = win
      ? `窗内展开 ${range.lo}–${range.hi} mm · 全长 ${data.length} mm · 折后 ${data.folded_length} mm`
      : `展开 ${data.length} mm · 省道 ${data.total_dart_width} mm · 折后 ${data.folded_length} mm`;
  }
  renderZoomControls(win);
}

// 刻度始终标注展开原位（放大时亦然），窗口端点也补刻度。
function renderTicks(side, lo, hi, pct) {
  const host = $(`#ticks-${side}`);
  host.textContent = "";
  const step = niceStep(Math.max(1, hi - lo));
  const ticks = new Set();
  for (let x = Math.ceil(lo / step) * step; x <= hi; x += step) ticks.add(x);
  ticks.add(lo);
  ticks.add(hi);
  for (const x of [...ticks].sort((p, q) => p - q)) {
    host.appendChild(el("span", {
      style: `left:${pct(x)}%`,
      text: String(x),
    }));
  }
}

function niceStep(span) {
  const raw = span / 6;
  const candidates = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000];
  for (const c of candidates) if (c >= raw) return c;
  return 10000;
}

function pointToMm(event, side) {
  const ruler = $(`#ruler-${side}`);
  const rect = ruler.getBoundingClientRect();
  const range = visibleRange(side);
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  return Math.round(range.lo + ratio * (range.hi - range.lo));
}

function isInsideDart(x, darts) {
  return darts.some((d) => x > d.start && x < d.end);
}

async function selectPoint(side, x) {
  if (!state.data) return;
  if (state.data.alignment.state !== "ready") {
    toast("两侧折后不等长，对位暂停；请先调整折法让两侧等长。", true);
    return;
  }
  const darts = state.data.config[`side_${side}`].darts;
  if (isInsideDart(x, darts)) {
    const dart = darts.find((d) => x > d.start && x < d.end);
    toast(`省道内部（${dart.start}–${dart.end} mm）不可选；可点省道两端。`, true);
    return;
  }
  showErrors("#map-errors", []);
  const result = await api("/api/map", { method: "POST", body: { side, x } });
  if (!result.ok) {
    toast(result.data.error || "对位失败", true);
    showErrors("#map-errors", [result.data.error || "对位失败"]);
    return;
  }
  state.selected = { side, x, walk: result.data.source.walk };
  state.mapping = result.data;
  if (state.zoom) {
    // 放大中点中新位置：窗口跟着最近点中的展开原位重新定窗
    state.zoom.anchor = { side, x };
  }
  renderRulers();
  renderMapping();
  updateRegisterButton();
}

// ---------- 放大窗口控件 ----------

// 读取「两边各看多少走缝毫米」：必须是正整数。
function readZoomRadius(quiet = false) {
  const raw = $("#zoom-radius").value;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 1) {
    if (!quiet) toast("窗宽需为正整数毫米（两边各看的走缝距离）。", true);
    return null;
  }
  return n;
}

function enterZoom() {
  if (!state.data || state.data.alignment.state !== "ready") {
    toast("两侧折后不等长，对位暂停，不能放大。", true);
    return;
  }
  if (!state.selected) {
    toast("先在标尺上点中一个有效原位，再放大它附近。", true);
    return;
  }
  const radius = readZoomRadius();
  if (radius === null) return;
  state.zoom = { radius, anchor: { side: state.selected.side, x: state.selected.x } };
  renderRulers();
}

function exitZoom() {
  state.zoom = null;
  renderRulers();
}

function renderZoomControls(win) {
  const ready = state.data.alignment.state === "ready";
  const zoomed = Boolean(win);
  $("#zoom-in").disabled = !ready || !state.selected;
  $("#zoom-in").textContent = zoomed ? "以选中点重新定窗" : "放大选中点附近";
  $("#zoom-out").disabled = !zoomed;
  const status = $("#zoom-status");
  if (zoomed) {
    const anchor = state.zoom.anchor;
    const walk = walkOfFlat(sideDataFor(anchor.side), anchor.x);
    status.textContent =
      `放大中：走缝 ${win.lo}–${win.hi} mm（锚点 ${anchor.side === "a" ? "A" : "B"} `
      + `${anchor.x} mm → 走缝 ${walk} mm，两边各 ${state.zoom.radius} mm）`;
  } else {
    status.textContent = state.zoom ? "整尺（锚点失效）" : "整尺";
  }
}

function renderMapping() {
  const host = $("#mapping");
  if (!state.data) return;
  host.textContent = "";
  const paused = state.data.alignment.state !== "ready";
  host.classList.toggle("paused", paused);

  if (!state.mapping) {
    host.appendChild(el("p", {
      class: "placeholder",
      text: paused
        ? "两侧折后不等长，对位暂停。记号仍保留在纸样原位。"
        : "尚未点选。点标尺上任一可走缝位置开始对位。",
    }));
    return;
  }

  const { source, target } = state.mapping;
  const sideName = (s) => (s === "a" ? "缝线 A" : "缝线 B");
  const fold = target.fold;
  const pointsText = target.points
    .map((p) => `${p.x} mm（${p.label}）`)
    .join(" + ");

  host.appendChild(el("dl", { class: "map-grid" }, [
    el("dt", { text: "点选" }),
    el("dd", { text: `${sideName(source.side)} 展开原位 ${source.x} mm` }),
    el("dt", { text: "走缝距离" }),
    el("dd", { text: `${source.walk} mm（从起缝点起算）` }),
    el("dt", { text: "对侧原位" }),
    el("dd", { text: `${sideName(target.side)} ${pointsText}` }),
  ]));
  host.appendChild(el("p", {
    class: "map-note",
    text: fold
      ? "此处是折点：对侧省道两端折后并到同一点，两个端位都要标出。"
      : `对侧同一走缝距离的原位：${target.points[0].x} mm。`,
  }));
}

function updateRegisterButton() {
  const button = $("#register-mark");
  const paused = !state.data || state.data.alignment.state !== "ready";
  button.disabled = paused || !state.mapping;
}

async function registerMark() {
  if (!state.mapping) return;
  const { source, target } = state.mapping;
  const a = [], b = [];
  for (const p of target.points) {
    if (target.side === "a") a.push(p.x); else b.push(p.x);
  }
  if (source.side === "a") a.push(source.x); else b.push(source.x);
  const result = await api("/api/marks", { method: "POST", body: { a, b } });
  if (!result.ok) {
    toast(result.data.error || "登记失败", true);
    showErrors("#map-errors", [result.data.error || "登记失败"]);
    return;
  }
  showErrors("#map-errors", []);
  toast(result.data.message || "记号已登记");
  state.selected = null;
  state.mapping = null;
  applySnapshot(result.data);
}

// ---------- 记号列表 ----------

function renderMarks() {
  const { marks } = state.data;
  const host = $("#mark-list");
  host.textContent = "";
  const summary = $("#marks-summary");
  const redraw = marks.filter((m) => m.status !== "registered").length;
  const paused = state.data.alignment.state !== "ready";

  if (paused) {
    summary.textContent = `对位暂停，${marks.length} 个记号保留原位，评估结果暂不更新。`;
  } else if (!marks.length) {
    summary.textContent = "还没有登记记号。";
  } else if (redraw) {
    summary.textContent = `${marks.length} 个记号中 ${redraw} 个待重画，其余对得上。`;
  } else {
    summary.textContent = `${marks.length} 个记号全部对得上。`;
  }

  if (!marks.length) {
    host.appendChild(el("li", { class: "marks-empty", text: "登记后这里会列出纸样记号。" }));
    return;
  }

  for (const mark of marks) {
    const statusText = paused
      ? "暂停评估"
      : mark.status === "registered" ? "对得上" : "待重画";
    const badgeClass = paused ? "paused" : mark.status;
    const item = el("li", { class: `mark-item ${paused ? "" : mark.status}` }, [
      el("div", {}, [
        el("div", {
          class: "coords",
          text: `A: ${mark.a.join(" + ")} mm ↔ B: ${mark.b.join(" + ")} mm`,
        }),
        el("div", { class: "reason", text: mark.reason }),
      ]),
      el("div", { style: "display:flex;gap:.4rem;align-items:flex-start" }, [
        el("span", { class: `badge ${badgeClass}`, text: statusText }),
        el("button", {
          type: "button", class: "del", text: "删除",
          "data-id": mark.id, "aria-label": "删除该记号",
        }),
      ]),
    ]);
    host.appendChild(item);
  }

  host.querySelectorAll(".del").forEach((button) => {
    button.addEventListener("click", async () => {
      const result = await api(`/api/marks/${encodeURIComponent(button.dataset.id)}`, {
        method: "DELETE",
      });
      if (!result.ok) {
        toast(result.data.error || "删除失败", true);
        return;
      }
      toast(result.data.message || "记号已删除");
      applySnapshot(result.data);
    });
  });
}

// ---------- 事件绑定 ----------

function bind() {
  $$(".ruler").forEach((ruler) => {
    const side = ruler.parentElement.parentElement.dataset.side;
    ruler.addEventListener("click", (event) => {
      if (event.target.classList.contains("dart-zone")) {
        const x = pointToMm(event, side);
        if (isInsideDart(x, state.data.config[`side_${side}`].darts)) {
          toast("省道内部不可选；可点省道两端。", true);
          return;
        }
      }
      const x = pointToMm(event, side);
      selectPoint(side, x);
    });
    ruler.addEventListener("keydown", (event) => {
      const range = visibleRange(side);
      const cursor = Number(ruler.dataset.cursor ?? range.lo);
      let next = cursor;
      const step = event.shiftKey ? 10 : 1;
      if (event.key === "ArrowRight") next = Math.min(range.hi, cursor + step);
      else if (event.key === "ArrowLeft") next = Math.max(range.lo, cursor - step);
      else if (event.key === "Home") next = range.lo;
      else if (event.key === "End") next = range.hi;
      else if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectPoint(side, cursor);
        return;
      } else return;
      event.preventDefault();
      ruler.dataset.cursor = String(next);
      selectPoint(side, next);
    });
  });

  $$(".add-dart").forEach((button) => {
    button.addEventListener("click", () => {
      const side = button.dataset.side;
      const darts = collectDarts(side);
      if (darts.length >= MAX_DARTS) {
        toast(`每侧最多 ${MAX_DARTS} 段省道。`, true);
        return;
      }
      darts.push({ start: null, end: null });
      state.pendingConfig = true;
      renderDartRows(side, darts);
      markPending();
    });
  });

  $("#apply-config").addEventListener("click", async () => {
    showErrors("#config-errors", []);
    const config = configFromForm();
    const result = await api("/api/config", { method: "POST", body: { config } });
    if (!result.ok) {
      showErrors("#config-errors", result.data.errors || [result.data.error]);
      toast(result.data.error || "折法未通过校验", true);
      return;
    }
    state.pendingConfig = false;
    $("#apply-config").textContent = "更新折法并复核";
    state.selected = null;
    state.mapping = null;
    applySnapshot(result.data);
    toast(result.data.message || "折法已更新");
  });

  $("#reset-all").addEventListener("click", async () => {
    if (!window.confirm("清空当前折法和所有记号，恢复示例数据？")) return;
    const result = await api("/api/reset", { method: "POST" });
    if (!result.ok) {
      toast(result.data.error || "清空失败", true);
      return;
    }
    state.pendingConfig = false;
    state.selected = null;
    state.mapping = null;
    state.zoom = null; // 清空重来：直接回到整尺
    $("#apply-config").textContent = "更新折法并复核";
    applySnapshot(result.data);
    toast(result.data.message || "已清空");
  });

  $("#register-mark").addEventListener("click", registerMark);

  // 放大控件：进入/退出放大；放大中改窗宽立即按当前锚点重定窗
  $("#zoom-in").addEventListener("click", enterZoom);
  $("#zoom-out").addEventListener("click", exitZoom);
  $("#zoom-radius").addEventListener("input", () => {
    if (!state.zoom) return;
    const radius = readZoomRadius(true); // 输入过程中不打扰，非法值先不应用
    if (radius === null) return;
    state.zoom.radius = radius;
    renderRulers();
  });

  $("#recheck").addEventListener("click", async () => {
    const result = await api("/api/recheck", { method: "POST" });
    if (result.status === 409) {
      toast(result.data.message || "对位暂停", true);
    } else if (!result.ok) {
      toast(result.data.error || "复核失败", true);
    } else {
      toast(result.data.message || "已复核");
    }
    applySnapshot(result.data);
  });

  window.addEventListener("resize", () => {
    if (!state.data) return;
    renderRulers();
  });
}

async function boot() {
  bind();
  const result = await api("/api/state");
  if (!result.ok) {
    toast("无法读取状态，请刷新页面重试。", true);
    return;
  }
  applySnapshot(result.data);
}

boot();
