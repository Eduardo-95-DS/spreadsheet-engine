// Browser grid: draws only the visible window, edits through /api/edit,
// and shows past states with the history slider (read-only).
"use strict";

const ROWS = 30, COLS = 12;
let topRow = 0, leftCol = 0;    // first visible row and column (window.top is reserved)
let sel = { r: 0, c: 0 };
let version = 0, viewing = null; // viewing = past state number, or null for live
let cells = new Map();          // "r,c" -> {input, value}

const $ = (id) => document.getElementById(id);

function colName(c) {
  let s = ""; c += 1;
  while (c) { const m = (c - 1) % 26; s = String.fromCharCode(65 + m) + s; c = Math.floor((c - 1) / 26); }
  return s;
}

function isNum(v) { return v !== "" && !isNaN(Number(v)); }

function draw() {
  const t = $("grid");
  let html = "<tr><th class='rowh'></th>";
  for (let c = leftCol; c < leftCol + COLS; c++) html += `<th>${colName(c)}</th>`;
  html += "</tr>";
  for (let r = topRow; r < topRow + ROWS; r++) {
    html += `<tr><th class='rowh'>${r + 1}</th>`;
    for (let c = leftCol; c < leftCol + COLS; c++) {
      const cell = cells.get(r + "," + c);
      const v = cell ? cell.value : "";
      const cls = [];
      if (isNum(v)) cls.push("num");
      if (v.startsWith && v.startsWith("#")) cls.push("err");
      if (r === sel.r && c === sel.c) cls.push("sel");
      html += `<td data-r="${r}" data-c="${c}" class="${cls.join(" ")}">${escapeHtml(v)}</td>`;
    }
    html += "</tr>";
  }
  t.innerHTML = html;
  $("addr").textContent = colName(sel.c) + (sel.r + 1);
  const cur = cells.get(sel.r + "," + sel.c);
  if (document.activeElement !== $("formula")) $("formula").value = cur ? cur.input : "";
  $("formula").disabled = viewing !== null;
  document.body.classList.toggle("past", viewing !== null);
  $("state").textContent = viewing === null ? `live (${version} edits)` : `state ${viewing} of ${version}`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
}

async function load() {
  const at = viewing === null ? "" : `&at=${viewing}`;
  const t0 = performance.now();
  const res = await fetch(`/api/window?r0=${topRow}&c0=${leftCol}&r1=${topRow + ROWS - 1}&c1=${leftCol + COLS - 1}${at}`);
  const data = await res.json();
  cells = new Map(data.cells.map((x) => [x.r + "," + x.c, x]));
  version = data.version;
  $("slider").max = version;
  if (viewing === null) $("slider").value = version;
  draw();
  $("status").textContent = `drawn in ${Math.round(performance.now() - t0)} ms (server ${data.ms} ms)`;
  document.body.dataset.drawn = String(Date.now());
}

async function save() {
  const input = $("formula").value;
  const res = await fetch("/api/edit", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ row: sel.r, col: sel.c, input }),
  });
  const data = await res.json();
  $("status").textContent = `${data.recalculated} cells recalculated in ${data.ms} ms`;
  sel.r += 1;
  if (sel.r >= topRow + ROWS) topRow += 1;
  await load();
}

$("grid").addEventListener("click", (e) => {
  const td = e.target.closest("td");
  if (!td) return;
  sel = { r: Number(td.dataset.r), c: Number(td.dataset.c) };
  draw();
});

$("formula").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); save(); }
  if (e.key === "Escape") { $("formula").blur(); draw(); }
});

document.addEventListener("keydown", (e) => {
  if (document.activeElement === $("formula") || document.activeElement === $("slider")) return;
  const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1],
                  PageUp: [-ROWS, 0], PageDown: [ROWS, 0] };
  if (e.key in moves) {
    e.preventDefault();
    const [dr, dc] = moves[e.key];
    sel.r = Math.max(0, sel.r + dr); sel.c = Math.max(0, sel.c + dc);
    let reload = false;
    if (sel.r < topRow) { topRow = sel.r; reload = true; }
    if (sel.r >= topRow + ROWS) { topRow = sel.r - ROWS + 1; reload = true; }
    if (sel.c < leftCol) { leftCol = sel.c; reload = true; }
    if (sel.c >= leftCol + COLS) { leftCol = sel.c - COLS + 1; reload = true; }
    reload ? load() : draw();
  } else if (e.key === "Enter" && viewing === null) {
    $("formula").focus();
  }
});

$("wrap").addEventListener("wheel", (e) => {
  e.preventDefault();
  const step = Math.sign(e.deltaY) * 3;
  topRow = Math.max(0, topRow + step);
  load();
}, { passive: false });

$("slider").addEventListener("input", () => {
  const v = Number($("slider").value);
  viewing = v === version ? null : v;
  load();
});

$("live").addEventListener("click", () => { viewing = null; load(); });

load();
