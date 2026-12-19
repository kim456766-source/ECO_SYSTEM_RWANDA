/* ECOSMART RWANDA - live drawing of a bin's ESP32 node (same LEDs as the real / Wokwi board).
 *
 *   EcoBoard.svg({ fill, heightCm, weightKg, tempC, perishable, online, device, code })
 *
 * fill = measured level (%) from the readings; the LEDs follow the firmware rule:
 * green < 80 %, orange 80-94 %, red >= 95 % (blinking). Offline: all LEDs off.
 *
 *   EcoBoard.leds(fill, online)   just the three LEDs (for householders / main-bin managers)
 */
(function () {
  "use strict";
  const ALMOST_FULL = 80, FULL = 95;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const COLORS = { green: "#22c55e", orange: "#f59e0b", red: "#ef4444", off: "#94a3b8" };

  function injectStyle() {
    if (document.getElementById("esp-board-style")) return;
    const st = document.createElement("style");
    st.id = "esp-board-style";
    st.textContent = `
      .esp-board { width: 100%; max-height: 190px; display: block; }
      .esp-board .led { opacity: .18; }
      .esp-board .led.on { opacity: 1; }
      .esp-board.red .led.r.on { animation: espb-blink 1s steps(2, start) infinite; }
      @keyframes espb-blink { to { opacity: .3; } }
      .eco-leds { display: inline-flex; gap: 6px; padding: 4px 8px; background: #1f2933; border-radius: 12px; vertical-align: middle; }
      .eco-leds i { width: 13px; height: 13px; border-radius: 50%; opacity: .2; display: inline-block; }
      .eco-leds i.g { background: #22c55e; } .eco-leds i.o { background: #f59e0b; } .eco-leds i.r { background: #ef4444; }
      .eco-leds i.on { opacity: 1; } .eco-leds i.g.on { box-shadow: 0 0 7px 2px rgba(34,197,94,.75); }
      .eco-leds i.o.on { box-shadow: 0 0 7px 2px rgba(245,158,11,.75); }
      .eco-leds i.r.on { box-shadow: 0 0 7px 2px rgba(239,68,68,.8); animation: espb-blink 1s steps(2, start) infinite; }
      @media (prefers-reduced-motion: reduce) { .esp-board .led.r.on, .eco-leds i.r.on { animation: none !important; } }`;
    document.head.appendChild(st);
  }

  function state(fill, online) {
    if (online === false || fill === null || fill === undefined || isNaN(fill)) return "off";
    return fill >= FULL ? "red" : fill >= ALMOST_FULL ? "orange" : "green";
  }

  function svg(o) {
    injectStyle();
    const raw = o.fill === null || o.fill === undefined || o.fill === "" ? null : parseFloat(o.fill);
    const fill = raw === null || isNaN(raw) ? null : Math.max(0, Math.min(100, raw));
    const st = state(fill, o.online);
    const height = parseFloat(o.heightCm) || 150;
    const distance = fill === null ? null : Math.round(height * (1 - fill / 100));
    const weight = o.weightKg === null || o.weightKg === undefined || o.weightKg === "" ? null : parseFloat(o.weightKg);
    const temp = o.tempC === null || o.tempC === undefined || o.tempC === "" ? null : parseFloat(o.tempC);
    const color = COLORS[st];
    // bin cross-section
    const binY = 46, binH = 118, level = fill === null ? 0 : binH * fill / 100, surface = binY + binH - level;
    const led = (cls, cy, on, c, label) => `
      <circle class="led ${cls} ${on ? "on" : ""}" cx="146" cy="${cy}" r="7" fill="${c}" ${on ? 'filter="url(#espb-glow)"' : ""}/>
      <text x="158" y="${cy + 4}" font-size="10" fill="#cbd5e1">${label}</text>`;
    const label = `${esc(o.device || "ESP32")} ${fill === null ? "no reading" : fill.toFixed(0) + " % full"}`;
    return `<svg class="esp-board ${st}" viewBox="0 0 330 200" role="img" aria-label="ESP32 node ${label}">
      <defs><filter id="espb-glow" x="-1" y="-1" width="3" height="3"><feGaussianBlur stdDeviation="2.2" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>
      <!-- bin with ultrasonic sensor in the lid -->
      <rect x="10" y="34" width="84" height="9" rx="2" fill="#475569"/>
      <rect x="31" y="20" width="42" height="14" rx="2" fill="#2563eb"/>
      <circle cx="42" cy="27" r="5" fill="#cbd5e1"/><circle cx="62" cy="27" r="5" fill="#cbd5e1"/>
      <rect x="16" y="${binY}" width="72" height="${binH}" rx="4" fill="#f1f5f9" stroke="#64748b" stroke-width="2"/>
      ${level > 0 ? `<rect x="18" y="${surface}" width="68" height="${level - 2}" rx="2" fill="${color}" opacity=".85"/>` : ""}
      ${distance !== null ? `<line x1="52" y1="34" x2="52" y2="${Math.max(surface, 44)}" stroke="#2563eb" stroke-width="1.5" stroke-dasharray="3 3"/>
        <text x="56" y="${Math.min(Math.max((34 + surface) / 2, 56), 150)}" font-size="10" fill="#1e3a8a">${distance} cm</text>` : ""}
      <text x="52" y="180" font-size="10" text-anchor="middle" fill="#64748b">bin ${height.toFixed(0)} cm</text>
      <text x="52" y="194" font-size="11" text-anchor="middle" font-weight="700" fill="${color}">${fill === null ? "—" : fill.toFixed(0) + " %"}</text>
      <!-- wires -->
      <path d="M73 27 H108 V60 H122" fill="none" stroke="#7c3aed" stroke-width="2"/>
      <path d="M94 150 H122" fill="none" stroke="#0ea5e9" stroke-width="2"/>
      <!-- ESP32 board -->
      <rect x="122" y="22" width="200" height="150" rx="10" fill="#0f172a" stroke="#334155" stroke-width="2"/>
      <text x="134" y="42" font-size="11" font-weight="700" fill="#e2e8f0">${esc(o.device || "ESP32")}</text>
      <path d="M262 34 q6 -7 12 0 M265 38 q3 -3 6 0" fill="none" stroke="${o.online === false ? "#64748b" : "#22c55e"}" stroke-width="2" stroke-linecap="round"/>
      <circle cx="268" cy="41" r="1.8" fill="${o.online === false ? "#64748b" : "#22c55e"}"/>
      <rect x="214" y="56" width="62" height="46" rx="4" fill="#cbd5e1"/>
      <text x="245" y="84" font-size="12" font-weight="700" text-anchor="middle" fill="#334155">ESP32</text>
      ${led("g", 66, st === "green", COLORS.green, "OK")}
      ${led("o", 92, st === "orange", COLORS.orange, "≥80%")}
      ${led("r", 118, st === "red", COLORS.red, "FULL")}
      <text x="134" y="162" font-size="10" fill="#cbd5e1">⚖ ${weight === null || isNaN(weight) ? "—" : weight.toFixed(1) + " kg"}</text>
      ${o.perishable ? `<rect x="214" y="114" width="40" height="44" rx="3" fill="#f8fafc"/>
        ${[0, 1, 2, 3].map((i) => `<line x1="219" y1="${121 + i * 7}" x2="249" y2="${121 + i * 7}" stroke="#cbd5e1"/>`).join("")}
        <text x="234" y="153" font-size="8" text-anchor="middle" fill="#475569">DHT22</text>
        <text x="262" y="140" font-size="11" fill="#fbbf24">${temp === null || isNaN(temp) ? "—" : temp.toFixed(0) + "°C"}</text>` : ""}
    </svg>`;
  }

  const LABEL = { green: "Normal", orange: "Almost full", red: "Full", off: "Sensor offline" };

  /** The three LEDs only, lit like the bin's ESP32 (driven by the latest reading). */
  function leds(fillPct, online) {
    injectStyle();
    const f = fillPct === null || fillPct === undefined || fillPct === "" ? NaN : parseFloat(fillPct);
    const st = state(f, online);
    return `<span class="eco-leds" role="img" aria-label="Bin LEDs: ${LABEL[st]}" title="${LABEL[st]}">
      <i class="g ${st === "green" ? "on" : ""}"></i><i class="o ${st === "orange" ? "on" : ""}"></i><i class="r ${st === "red" ? "on" : ""}"></i></span>`;
  }

  // LED level = the more constraining of fill (volume) and weight utilisation, same rule as the backend
  function level(fill, weightUtil) {
    const f = parseFloat(fill), w = parseFloat(weightUtil);
    if (isNaN(f) && isNaN(w)) return null;
    return Math.max(isNaN(f) ? 0 : f, isNaN(w) ? 0 : w);
  }

  // "Collector: collector2 (Name) · CR-000089" for a bin's open collection request
  function assignee(req) {
    if (!req) return "";
    const e = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const who = req.assignee_username
      ? `${e(req.role || "Collector")}: <strong>${e(req.assignee_username)}</strong>${req.assignee_name && req.assignee_name !== req.assignee_username ? ` (${e(req.assignee_name)})` : ""}`
      : `<span class="text-danger">Waiting for a ${e((req.role || "collector").toLowerCase())}</span>`;
    return `<div class="small mt-1"><i class="bi bi-person-badge me-1"></i>${who} <span class="text-muted">· ${e(req.code)}</span></div>`;
  }

  window.EcoBoard = { svg, leds, state, level, assignee, label: (f, online) => LABEL[state(parseFloat(f), online)], ALMOST_FULL, FULL };
})();
