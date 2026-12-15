// Small dependency-free line chart with a crosshair tooltip and a data table.
// Used by both the run report and the history page.
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";

  function el(tag, attrs, parent) {
    const node = document.createElementNS(NS, tag);
    for (const k in attrs) node.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(node);
    return node;
  }

  function niceStep(range, count) {
    const raw = range / Math.max(count, 1);
    const mag = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const norm = raw / mag;
    const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
    return step * mag;
  }

  function niceTicks(max, count) {
    if (!(max > 0)) return [0, 1];
    const step = niceStep(max, count);
    const ticks = [];
    for (let v = 0; v <= max + step * 0.001; v += step) ticks.push(+v.toFixed(10));
    if (ticks[ticks.length - 1] < max) ticks.push(+(ticks[ticks.length - 1] + step).toFixed(10));
    return ticks;
  }

  function compact(v) {
    const a = Math.abs(v);
    if (a >= 1e6) return (v / 1e6).toFixed(a >= 1e7 ? 0 : 1).replace(/\.0$/, "") + "M";
    if (a >= 1e4) return (v / 1e3).toFixed(a >= 1e5 ? 0 : 1).replace(/\.0$/, "") + "K";
    if (a >= 1000) return Math.round(v).toLocaleString();
    if (a >= 10 || v === 0) return String(Math.round(v * 10) / 10);
    return String(Math.round(v * 100) / 100);
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // opts: { x: [...], xFormat(v, i, short), series: [{ name, color, values }], yFormat(v),
  //         yTick(v), markers, onClick(i), tableHeader, height,
  //         refLines: [{ name, value }]   dashed limit lines, named at the right end
  //         failed: [bool]                runs to mark with a failure marker
  //         connectGaps                   draw each series through missing points }
  function lineChart(root, opts) {
    const series = opts.series;
    const n = opts.x.length;
    const yFormat = opts.yFormat || compact;
    const yTick = opts.yTick || compact;
    const refs = (opts.refLines || []).filter((r) => r && r.value != null && isFinite(r.value));
    const failed = opts.failed || [];

    root.innerHTML = "";
    if (series.length > 1) {
      const legend = document.createElement("div");
      legend.className = "legend";
      legend.innerHTML = series.map((s) => `<span><i style="background:${s.color}"></i>${escapeHtml(s.name)}</span>`).join("");
      root.appendChild(legend);
    }
    const box = document.createElement("div");
    box.className = "chart";
    if (opts.height) box.style.height = opts.height + "px";
    root.appendChild(box);

    if (n === 0) {
      box.innerHTML = '<div class="empty">No data yet</div>';
      return;
    }

    const tip = document.createElement("div");
    tip.className = "tooltip";
    box.appendChild(tip);

    function draw() {
      box.querySelectorAll("svg").forEach((s) => s.remove());
      const W = box.clientWidth || 600;
      const H = box.clientHeight || 240;
      let maxY = 0;
      series.forEach((s) => s.values.forEach((v) => { if (v != null && v > maxY) maxY = v; }));
      refs.forEach((r) => { if (r.value > maxY) maxY = r.value; });
      const ticks = niceTicks(maxY, 4);
      const top = ticks[ticks.length - 1] || 1;
      const labelW = Math.max(...ticks.map((t) => yTick(t).length)) * 7 + 8;
      const m = { l: labelW, r: 12, t: refs.length ? 18 : 8, b: 24 };
      const pw = W - m.l - m.r;
      const ph = H - m.t - m.b;
      const xs = (i) => m.l + (n === 1 ? pw / 2 : (i / (n - 1)) * pw);
      const ys = (v) => m.t + ph - (v / top) * ph;

      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label || "" }, null);
      box.insertBefore(svg, tip);

      ticks.forEach((t) => {
        const y = ys(t);
        el("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: t === 0 ? "baseline" : "gridline" }, svg);
        const lbl = el("text", { x: m.l - 8, y: y + 4, "text-anchor": "end", class: "tick" }, svg);
        lbl.textContent = yTick(t);
      });

      // X ticks: about one per 110px, always including the ends.
      const want = Math.max(2, Math.min(n, Math.floor(pw / 110)));
      const idx = new Set([0, n - 1]);
      for (let k = 1; k < want - 1; k++) idx.add(Math.round((k * (n - 1)) / (want - 1)));
      [...idx].sort((a, b) => a - b).forEach((i) => {
        const x = xs(i);
        const anchor = n === 1 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle";
        const lbl = el("text", { x, y: H - 6, "text-anchor": anchor, class: "tick" }, svg);
        lbl.textContent = opts.xFormat ? opts.xFormat(opts.x[i], i, true) : String(opts.x[i]);
      });

      // Limit lines sit over the grid and under the data, named at the right end.
      refs.forEach((r) => {
        const y = ys(r.value);
        el("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: "refline" }, svg);
      });

      series.forEach((s) => {
        let d = "";
        let pen = false;
        s.values.forEach((v, i) => {
          if (v == null) { if (!opts.connectGaps) pen = false; return; }
          d += (pen ? "L" : "M") + xs(i).toFixed(1) + " " + ys(v).toFixed(1);
          pen = true;
        });
        el("path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
        if (opts.markers || n === 1) {
          s.values.forEach((v, i) => {
            if (v != null) el("circle", { cx: xs(i), cy: ys(v), r: 4, fill: s.color, class: "dot" }, svg);
          });
        }
        // Failed runs: a critical ring with a cross, so the state never rests on colour alone.
        s.values.forEach((v, i) => {
          if (v == null || !failed[i]) return;
          const g = el("g", { class: "fail-mark", transform: `translate(${xs(i).toFixed(1)} ${ys(v).toFixed(1)})` }, svg);
          el("circle", { r: 6 }, g);
          el("path", { d: "M-2.5 -2.5L2.5 2.5M2.5 -2.5L-2.5 2.5" }, g);
        });
      });

      // Limit names go on top of the data, with a halo so a line passing behind can't hide them.
      refs.forEach((r) => {
        const lbl = el("text", { x: W - m.r, y: ys(r.value) - 5, "text-anchor": "end", class: "reflabel" }, svg);
        lbl.textContent = r.name + " " + yFormat(r.value);
      });

      const cross = el("line", { y1: m.t, y2: m.t + ph, class: "crosshair", visibility: "hidden" }, svg);
      const focus = series.map((s) => el("circle", { r: 5, fill: s.color, class: "dot", visibility: "hidden" }, svg));
      const hit = el("rect", { x: m.l, y: 0, width: pw, height: H, class: "hit" }, svg);
      if (opts.onClick) hit.style.cursor = "pointer";

      function nearest(evt) {
        const r = svg.getBoundingClientRect();
        const px = ((evt.clientX - r.left) / r.width) * W;
        if (n === 1) return 0;
        return Math.max(0, Math.min(n - 1, Math.round(((px - m.l) / pw) * (n - 1))));
      }
      function show(evt) {
        const i = nearest(evt);
        const x = xs(i);
        cross.setAttribute("x1", x); cross.setAttribute("x2", x);
        cross.setAttribute("visibility", "visible");
        series.forEach((s, k) => {
          const v = s.values[i];
          if (v == null) { focus[k].setAttribute("visibility", "hidden"); return; }
          focus[k].setAttribute("cx", x); focus[k].setAttribute("cy", ys(v));
          focus[k].setAttribute("visibility", "visible");
        });
        const head = opts.xFormat ? opts.xFormat(opts.x[i], i, false) : String(opts.x[i]);
        tip.innerHTML = `<div class="t-head">${escapeHtml(head)}</div>` + series.map((s) =>
          `<div class="t-row"><i style="background:${s.color}"></i>${escapeHtml(s.name)}<b>${s.values[i] == null ? "–" : escapeHtml(yFormat(s.values[i]))}</b></div>`
        ).join("") + refs.map((r) =>
          `<div class="t-row"><i class="ref"></i>${escapeHtml(r.name)}<b>${escapeHtml(yFormat(r.value))}</b></div>`
        ).join("") + (failed[i] ? '<div class="t-row t-fail">✕ Failed its limits</div>' : "")
          + (opts.onClick ? '<div class="t-head" style="margin:4px 0 0">Click to open</div>' : "");
        tip.style.display = "block";
        const scale = box.clientWidth / W;
        let left = x * scale + 12;
        if (left + tip.offsetWidth > box.clientWidth) left = x * scale - tip.offsetWidth - 12;
        tip.style.left = Math.max(0, left) + "px";
        tip.style.top = "8px";
      }
      function hide() {
        cross.setAttribute("visibility", "hidden");
        focus.forEach((f) => f.setAttribute("visibility", "hidden"));
        tip.style.display = "none";
      }
      hit.addEventListener("mousemove", show);
      hit.addEventListener("mouseleave", hide);
      hit.addEventListener("touchstart", (e) => show(e.touches[0]), { passive: true });
      if (opts.onClick) hit.addEventListener("click", (e) => opts.onClick(nearest(e)));
    }

    draw();
    let pending;
    new ResizeObserver(() => { cancelAnimationFrame(pending); pending = requestAnimationFrame(draw); }).observe(box);

    // Table view of the same numbers.
    const det = document.createElement("details");
    det.className = "data";
    const hasFail = failed.some(Boolean);
    const head = `<tr><th class="left">${escapeHtml(opts.tableHeader || "Point")}</th>` + series.map((s) => `<th>${escapeHtml(s.name)}</th>`).join("") +
      refs.map((r) => `<th>${escapeHtml(r.name)}</th>`).join("") + (hasFail ? '<th class="left">Result</th>' : "") + "</tr>";
    const rows = opts.x.map((xv, i) => `<tr><td>${escapeHtml(opts.xFormat ? opts.xFormat(xv, i, false) : xv)}</td>` +
      series.map((s) => `<td>${s.values[i] == null ? "–" : escapeHtml(yFormat(s.values[i]))}</td>`).join("") +
      refs.map((r) => `<td>${escapeHtml(yFormat(r.value))}</td>`).join("") +
      (hasFail ? `<td class="left">${failed[i] ? "Failed" : "Passed"}</td>` : "") + "</tr>").join("");
    det.innerHTML = `<summary>Show data</summary><div class="scroll"><table><thead>${head}</thead><tbody>${rows}</tbody></table></div>`;
    root.appendChild(det);
  }

  // A tiny trend line with no axes, for the test cards. The last point is dotted;
  // failed runs get the same failure marker as the full charts.
  function sparkline(root, values, opts) {
    opts = opts || {};
    const W = 160, H = 36, pad = 5;
    const vals = values.filter((v) => v != null);
    root.innerHTML = "";
    if (!vals.length) return;
    const max = Math.max(...vals), min = Math.min(...vals);
    const span = max - min || 1;
    const n = values.length;
    const xs = (i) => pad + (n === 1 ? (W - 2 * pad) / 2 : (i / (n - 1)) * (W - 2 * pad));
    const ys = (v) => H - pad - ((v - min) / span) * (H - 2 * pad);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", role: "img", "aria-label": opts.label || "" }, root);
    let d = "";
    values.forEach((v, i) => { if (v != null) d += (d ? "L" : "M") + xs(i).toFixed(1) + " " + ys(v).toFixed(1); });
    el("path", { d, fill: "none", stroke: opts.color || "var(--series-1)", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    (opts.failed || []).forEach((f, i) => {
      if (!f || values[i] == null) return;
      el("circle", { cx: xs(i), cy: ys(values[i]), r: 3, class: "spark-fail" }, svg);
    });
    const last = n - 1;
    if (values[last] != null) el("circle", { cx: xs(last), cy: ys(values[last]), r: 3.5, fill: opts.color || "var(--series-1)", class: "dot" }, svg);
  }

  window.Charts = { lineChart, sparkline, compact, escapeHtml };
})();
