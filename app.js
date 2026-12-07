/* app.js — renders one evidence file into the page. No numbers of its own.
 *
 * The contract is docs/reviews/2026-12-02-pluto-evidence-contract.md (schema
 * `pluto.evidence/2`). `render(evidence)` returns HTML as a string so node can
 * test it without a browser (`node test.js`); in a browser it fills #app.
 */
(function (root) {
  "use strict";

  var nf = new Intl.NumberFormat("en-US");

  function num(n) {
    return typeof n === "number" && isFinite(n) ? nf.format(n) : "";
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function ms(n) {
    return typeof n === "number" && isFinite(n) ? num(n) + " ms" : "—";
  }

  /* D5: R0, R1a, R1b, R1, R2 … R8, R10 — the number, then the letter. */
  function gateKey(id) {
    var m = /^([A-Za-z]+)(\d+)([a-z]*)$/.exec(String(id || ""));
    if (!m) return [Number.MAX_SAFE_INTEGER, "~", String(id || "")];
    // D5 puts the suffixed gates first: R1a, R1b, then R1. "~" sorts after a-z.
    return [parseInt(m[2], 10), m[3] || "~", m[1]];
  }
  function sortGates(gates) {
    return (gates || []).slice().sort(function (a, b) {
      var ka = gateKey(a.id), kb = gateKey(b.id);
      if (ka[2] !== kb[2]) return ka[2] < kb[2] ? -1 : 1;
      if (ka[0] !== kb[0]) return ka[0] - kb[0];
      return ka[1] < kb[1] ? -1 : ka[1] > kb[1] ? 1 : 0;
    });
  }

  var LABEL = {
    pass: "pass",
    fail: "fail",
    not_judged: "not judged",
    retired: "retired",
  };

  /* D2: retired gates are ignored; any fail is FAIL; otherwise any not judged
   * (or no judged gate at all) is NOT JUDGED; otherwise PASS. */
  function deriveVerdict(e) {
    var judged = (e.gates || []).filter(function (g) {
      return g.status !== "retired";
    });
    if (!judged.length) return "NOT JUDGED";
    if (judged.some(function (g) { return g.status === "fail"; })) return "FAIL";
    if (judged.some(function (g) { return g.status === "not_judged"; })) return "NOT JUDGED";
    return "PASS";
  }

  function verdictOf(e) {
    var derived = deriveVerdict(e);
    if (e.verdict && e.verdict !== derived) {
      return {
        word: "FAIL",
        note:
          "The file says " + e.verdict + " but the gates say " + derived +
          ", so this page shows FAIL.",
      };
    }
    return { word: derived, note: "" };
  }

  function envStrip(release, generatedAt) {
    if (!release) return "";
    var p = release.profile || {};
    var bits = [
      release.name, release.commit, release.driver, release.kernel, release.gpu,
      p.console, p.resolution, p.output,
      p.ray_tracing ? "RT " + p.ray_tracing : "",
      p.frame_generation ? "FG " + p.frame_generation : "",
      p.fps_cap ? "cap " + num(p.fps_cap) + " fps" : "",
    ].filter(Boolean);
    var cells = bits.map(function (b) {
      return '<span class="env-bit">' + esc(b) + "</span>";
    });
    if (generatedAt) cells.push('<span class="env-bit env-at">' + esc(generatedAt) + "</span>");
    return '<p class="env-strip">' + cells.join("") + "</p>";
  }

  function gateRows(e) {
    var gates = sortGates(e.gates);
    if (!gates.length) return "";
    var body = gates.map(function (g) {
      var status = g.status || "not_judged";
      var cls = status === "retired" ? "status" : "status status-" + status;
      var measured =
        typeof g.measured === "number"
          ? '<span class="v">' + num(g.measured) + "</span>" +
            (g.unit ? ' <span class="u">' + esc(g.unit) + "</span>" : "")
          : '<span class="none">—</span>';
      var bound =
        typeof g.bound === "number"
          ? '<span class="v">' + num(g.bound) + "</span>" +
            (g.bound_unit ? ' <span class="u">' + esc(g.bound_unit) + "</span>" : "")
          : "";
      return (
        '<tr class="gate gate-' + esc(status) + '">' +
        '<th scope="row">' + esc(g.id) + "</th>" +
        "<td>" + esc(g.title || "") + "</td>" +
        '<td><span class="' + cls + '">' + esc(LABEL[status] || status) + "</span></td>" +
        '<td class="col-measured">' + measured + "</td>" +
        '<td class="col-bound">' + bound + "</td>" +
        '<td class="detail">' + esc(g.detail || "") + "</td>" +
        "</tr>"
      );
    });
    return (
      '<section class="panel" id="gates">' +
      "<h2>Gates</h2>" +
      '<div class="table-wrap"><table class="gates">' +
      "<caption>Each row is a pre-registered gate. The verdict is derived from them, not typed in.</caption>" +
      "<thead><tr><th scope=\"col\">ID</th><th scope=\"col\">Gate</th>" +
      '<th scope="col">Status</th><th scope="col">Measured</th>' +
      '<th scope="col">Bound</th><th scope="col">Detail</th></tr></thead>' +
      "<tbody>" + body.join("") + "</tbody></table></div>" +
      "</section>"
    );
  }

  function frameScale(perf) {
    var vals = [perf.median_ms, perf.p95_ms, perf.target_ms].filter(function (v) {
      return typeof v === "number" && isFinite(v);
    });
    if (!vals.length) return "";
    var max = Math.max.apply(null, vals) * 1.15 || 1;
    var w = 640, h = 52, pad = 8;
    function x(v) { return pad + (v / max) * (w - pad * 2); }
    // Labels are staggered (median above, the others below) so that 33.3 and
    // 43.8 do not overlap when the target and the median are close.
    function mark(v, cls, label, above) {
      if (typeof v !== "number" || !isFinite(v)) return "";
      var ty = above ? 11 : h - 4;
      var y1 = above ? 18 : 6;
      return '<line class="' + cls + '" x1="' + x(v).toFixed(1) + '" y1="' + y1 + '" x2="' +
             x(v).toFixed(1) + '" y2="' + (h - 20) + '"></line>' +
             '<text class="tick" x="' + x(v).toFixed(1) + '" y="' + ty +
             '" text-anchor="middle">' + esc(label) + "</text>";
    }
    return (
      '<svg class="frame-scale" viewBox="0 0 ' + w + " " + h + '" role="img" ' +
      'aria-label="Median, p95 and the target on one scale">' +
      '<line class="track" x1="' + pad + '" y1="' + (h - 20) + '" x2="' + (w - pad) +
      '" y2="' + (h - 20) + '"></line>' +
      mark(perf.median_ms, "m-median", "median " + num(perf.median_ms) + " ms", true) +
      mark(perf.p95_ms, "m-p95", "p95 " + num(perf.p95_ms) + " ms", false) +
      mark(perf.target_ms, "m-target", "target " + num(perf.target_ms) + " ms", false) +
      "</svg>"
    );
  }

  function framePanel(perf) {
    if (!perf) return "";
    var over =
      typeof perf.over_threshold_count === "number" && typeof perf.over_threshold_ms === "number"
        ? num(perf.over_threshold_count) + " samples over " + num(perf.over_threshold_ms) + " ms"
        : "";
    var rows = [
      ["median", ms(perf.median_ms)],
      ["p10", ms(perf.p10_ms)],
      ["p95", ms(perf.p95_ms)],
      ["target", ms(perf.target_ms)],
      [over || "over threshold", typeof perf.samples === "number" ? num(perf.samples) + " samples" : ""],
    ].filter(function (r) { return r[1]; });
    var cells = rows.map(function (r) {
      return '<div class="stat"><span class="stat-k">' + esc(r[0]) + "</span>" +
             '<span class="stat-v">' + esc(r[1]) + "</span></div>";
    });
    return (
      '<section class="panel" id="frame-time">' +
      "<h2>Frame time</h2>" +
      '<div class="stats">' + cells.join("") + "</div>" +
      frameScale(perf) +
      "<p class=\"fine\">The ticks are the measured median, the measured p95 and the target, on one scale; the samples are every frame report in the run.</p>" +
      "</section>"
    );
  }

  function memoryChart(mem) {
    var pts = (mem && mem.points) || [];
    if (pts.length < 2) return "";
    var w = 640, h = 200, pad = 34;
    var xs = pts.map(function (p) { return p.t_s; });
    var ys = pts.map(function (p) { return p.named_mb; });
    var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs);
    var y0 = 0, y1 = Math.max.apply(null, ys);
    if (typeof mem.baseline_mb === "number") y1 = Math.max(y1, mem.baseline_mb);
    if (!(x1 > x0)) return "";
    function sx(t) { return pad + ((t - x0) / (x1 - x0)) * (w - pad * 2); }
    function sy(v) { return h - pad - ((v - y0) / (y1 - y0 || 1)) * (h - pad * 2); }
    var line = pts.map(function (p) {
      return sx(p.t_s).toFixed(1) + "," + sy(p.named_mb).toFixed(1);
    }).join(" ");
    var steady =
      typeof mem.steady_start_s === "number" && mem.steady_start_s > x0
        ? '<rect class="steady" x="' + sx(mem.steady_start_s).toFixed(1) + '" y="' + pad +
          '" width="' + (w - pad - sx(mem.steady_start_s)).toFixed(1) +
          '" height="' + (h - pad * 2) + '"></rect>'
        : "";
    var ticks = [y0, Math.round(y1 / 2), y1].map(function (v) {
      return '<text class="tick" x="' + (pad - 6) + '" y="' + (sy(v) + 4).toFixed(1) +
             '" text-anchor="end">' + num(v) + "</text>";
    }).join("");
    var xticks = [x0, Math.round((x0 + x1) / 2), x1].map(function (t) {
      return '<text class="tick" x="' + sx(t).toFixed(1) + '" y="' + (h - pad + 16) +
             '" text-anchor="middle">' + num(t) + " s</text>";
    }).join("");
    return (
      '<svg class="memory-chart" viewBox="0 0 ' + w + " " + h + '" role="img" ' +
      'aria-label="Host memory named by the process over time">' +
      steady +
      '<polyline class="series" points="' + line + '"></polyline>' +
      ticks + xticks +
      "</svg>"
    );
  }

  function memoryPanel(mem, perf) {
    if (!mem) return "";
    var facts = [];
    if (typeof mem.baseline_mb === "number") facts.push(["baseline", num(mem.baseline_mb) + " MB"]);
    if (typeof mem.steady_delta_mb === "number") facts.push(["steady growth", num(mem.steady_delta_mb) + " MB"]);
    if (typeof mem.steady_cap_mb === "number") facts.push(["bound", num(mem.steady_cap_mb) + " MB"]);
    if (typeof mem.tail_mbps === "number") facts.push(["tail", num(mem.tail_mbps) + " MB/s"]);
    if (typeof mem.bound_mbps === "number") facts.push(["tail bound", num(mem.bound_mbps) + " MB/s"]);
    if (mem.verdict) facts.push(["memory verdict", String(mem.verdict)]);
    var cells = facts.map(function (f) {
      return '<div class="stat"><span class="stat-k">' + esc(f[0]) + "</span>" +
             '<span class="stat-v">' + esc(f[1]) + "</span></div>";
    });
    var chart = memoryChart(mem);
    var empty = chart
      ? ""
      : '<p class="fine">' +
        (mem.points && mem.points.length === 1
          ? "One sample: no chart, the numbers stand alone."
          : "No memory samples: no chart, the numbers stand alone.") +
        "</p>";
    return (
      '<section class="panel" id="memory">' +
      "<h2>Memory</h2>" +
      (mem.run ? '<p class="fine">Run ' + esc(mem.run) + "</p>" : "") +
      (chart ? '<div class="chart-wrap">' + chart + "</div>" : "") +
      empty +
      '<div class="stats">' + cells.join("") + "</div>" +
      "</section>"
    );
  }

  function runsTable(runs) {
    if (!runs || !runs.length) return "";
    var head =
      "<thead><tr>" +
      ["Run", "Seconds", "rc", "fps", "ms", "VRAM peak", "no_room", "Kernel errors",
       "named start → end", "Verdict", "Log"]
        .map(function (h) { return '<th scope="col">' + esc(h) + "</th>"; }).join("") +
      "</tr></thead>";
    var body = runs.map(function (r) {
      var named =
        typeof r.named_start_mb === "number" && typeof r.named_end_mb === "number"
          ? num(r.named_start_mb) + " → " + num(r.named_end_mb) + " MB"
          : "";
      var noise =
        r.no_room != null
          ? esc(String(r.no_room)) +
            (typeof r.no_room_pct === "number" ? " (" + num(r.no_room_pct) + " %)" : "")
          : "";
      return (
        '<tr class="run run-' + esc(r.verdict || "not_judged") + '">' +
        "<td>" + esc(r.name) + "</td>" +
        "<td>" + (typeof r.seconds === "number" ? num(r.seconds) : "") + "</td>" +
        "<td>" + (r.rc == null ? "" : esc(String(r.rc))) + "</td>" +
        "<td>" + (typeof r.fps_median === "number" ? num(r.fps_median) : "") + "</td>" +
        "<td>" + (typeof r.ms_median === "number" ? num(r.ms_median) : "") + "</td>" +
        "<td>" + (typeof r.vram_peak_mb === "number" ? num(r.vram_peak_mb) + " MB" : "") + "</td>" +
        "<td>" + noise + "</td>" +
        "<td>" + (r.kernel_errors == null ? "" : num(r.kernel_errors)) + "</td>" +
        "<td>" + named + "</td>" +
        "<td>" + esc(r.verdict || "") + "</td>" +
        '<td class="log">' + esc(r.log || "") + "</td>" +
        "</tr>"
      );
    });
    return (
      '<section class="panel" id="runs">' +
      "<h2>Runs</h2>" +
      '<div class="table-wrap"><table class="runs">' + head +
      "<tbody>" + body.join("") + "</tbody></table></div>" +
      '<p class="fine">Logs are named, never linked: this page loads nothing from outside itself.</p>' +
      "</section>"
    );
  }

  function limits(ev) {
    var list = (ev.known_limits || []).slice();
    var perf = ev.perf || {};
    var banner = "";
    if (perf.target_met === false && typeof perf.target_ms === "number") {
      var said = num(perf.target_ms) + " ms is not met";
      var already = list.some(function (t) { return String(t).indexOf(said) >= 0; });
      if (!already) banner = said;
    }
    if (!list.length && !banner) return "";
    var items = list.map(function (t) { return "<li>" + esc(t) + "</li>"; }).join("");
    return (
      '<section class="panel" id="known-limits">' +
      "<h2>Known limits</h2>" +
      (banner ? '<p class="banner">' + esc(banner) + "</p>" : "") +
      (items ? "<ul>" + items + "</ul>" : "") +
      "</section>"
    );
  }

  function render(ev) {
    ev = ev || {};
    var v = verdictOf(ev);
    var band =
      '<section class="band band-' + v.word.toLowerCase().replace(/\s+/g, "-") + '">' +
      '<p class="verdict">' + esc(v.word) + "</p>" +
      (v.note ? '<p class="band-note">' + esc(v.note) + "</p>" : "") +
      (ev.verdict_reason ? '<p class="band-reason">' + esc(ev.verdict_reason) + "</p>" : "") +
      "</section>";
    return (
      band +
      envStrip(ev.release, ev.generated_at) +
      gateRows(ev) +
      framePanel(ev.perf) +
      memoryPanel(ev.memory, ev.perf) +
      runsTable(ev.runs) +
      limits(ev)
    );
  }

  var api = { render: render, deriveVerdict: deriveVerdict, sortGates: sortGates, num: num };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.EvidenceApp = api;

  if (typeof document !== "undefined" && root.EVIDENCE) {
    var el = document.getElementById("app");
    if (el) el.innerHTML = render(root.EVIDENCE);
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
