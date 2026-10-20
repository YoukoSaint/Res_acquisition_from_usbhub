/* ResHub web UI. Everything user- or device-supplied is inserted with
   textContent / value, never innerHTML. */
(function () {
  "use strict";

  const MAX_POINTS = 30000;          // 30 s of data at 500 Hz, matches the Qt plot
  const SAVE_DELAY_MS = 400;
  const RECONNECT_MS = 1500;
  const LOG_LINES = 500;
  const COLOR_ROLES = [
    ["TEXT", "Text"], ["LIGHT", "Surface"], ["DARK", "Background"],
    ["LINE", "Borders"], ["ACCENT", "Accent"], ["GRID", "Chart grid"],
  ];
  const HEX = /^#[0-9A-Fa-f]{6}$/;
  const NAN_TEXT = "— Ω";
  const OVERLOAD_TEXT = "OL";          // reading reached the channel's full scale

  const $ = (id) => document.getElementById(id);
  const state = {
    boards: [], byModel: {}, settings: null, palette: null,
    model: null, running: false, connected: false, demo: false,
    times: [], series: [], plot: null, ws: null, fullScales: {},
    detected: null,       // the board the server last reported, followed once
    boardPinned: false,   // the user picked a board on this page; leave it alone
  };

  /* ── helpers ───────────────────────────────────────────── */
  async function api(path, options) {
    const response = await fetch(path, options);
    let body = null;
    try { body = await response.json(); } catch (_) { /* empty body */ }
    if (!response.ok) {
      const detail = body && body.detail;
      const message = typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : `HTTP ${response.status}`;
      throw new Error(message);
    }
    return body;
  }
  const post = (path, payload) => api(path, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  });

  function el(tag, props, children) {
    const node = Object.assign(document.createElement(tag), props || {});
    (children || []).forEach((child) => node.append(child));
    return node;
  }

  function log(line) {
    const pane = $("log");
    const lines = pane.textContent.split("\n").filter(Boolean);
    lines.push(line);
    pane.textContent = lines.slice(-LOG_LINES).join("\n") + "\n";
    pane.scrollTop = pane.scrollHeight;
  }
  const stamp = () => new Date().toTimeString().slice(0, 8);

  /* fullScale: the channel's upper limit in ohms, when the device reported one.
     A reading at full scale means an open or out-of-range input, not a value. */
  function formatResistance(value, fullScale) {
    if (value === null || value === undefined || !Number.isFinite(value)) return NAN_TEXT;
    if (fullScale > 0 && Math.abs(value) >= fullScale) return OVERLOAD_TEXT;
    const magnitude = Math.abs(value);
    const fmt = (v) => Number(v.toPrecision(5)).toLocaleString("en-US", { maximumFractionDigits: 6 });
    if (magnitude >= 1e6) return `${fmt(value / 1e6)} MΩ`;
    if (magnitude >= 1e3) return `${fmt(value / 1e3)} kΩ`;
    return `${fmt(value)} Ω`;
  }

  /* ── settings (per-board memory) ───────────────────────── */
  let saveTimer = null;
  function scheduleSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveSettings, SAVE_DELAY_MS);
  }

  function boardPrefs(model) { return (state.settings.board_prefs || {})[model] || {}; }

  function rememberCurrentBoard() {
    const prefs = state.settings.board_prefs = state.settings.board_prefs || {};
    prefs[state.model] = { sample_rate_hz: currentRate(), channels: activeChannels() };
  }

  function settingsPatch() {
    return {
      model: state.model,
      baudrate: Number($("baud").value),
      sample_rate_hz: currentRate(),
      window_seconds: Number($("window").value),
      palette_visible: !$("layout").classList.contains("palette-hidden"),
      // The whole map, not just the current board: the server merges it per
      // model, and sending only one entry would drop the board the user just
      // left (its new rate/channels would live in memory until the next save).
      board_prefs: state.settings.board_prefs || {},
    };
  }

  async function saveSettings() {
    clearTimeout(saveTimer);
    if (!state.model) return;
    rememberCurrentBoard();
    try {
      await post("/api/settings", settingsPatch());
    } catch (error) {
      log(`${stamp()}  ERROR    Save failed: ${error.message}`);
    }
  }

  /* ── board + channel selection ─────────────────────────── */
  function currentRate() {
    const value = Number($("rate").value);
    return Number.isFinite(value) && value > 0 ? value : 10;
  }

  function activeChannels() {
    return [...document.querySelectorAll("#channel-list input")]
      .filter((box) => box.checked).map((box) => Number(box.dataset.channel));
  }

  function buildBoardList() {
    const list = $("board-list");
    list.replaceChildren();
    state.boards.forEach((board) => {
      const box = el("input", { type: "checkbox", name: "board", value: board.model });
      box.dataset.model = board.model;
      box.addEventListener("change", () => onBoardPicked(board.model, box));
      const text = `${board.model}   ${board.channels} ch · ${board.max_sample_rate_hz} Hz`;
      const label = el("label", { className: "check", title: board.note || "" }, [box, el("span", { textContent: text })]);
      if (board.experimental) label.append(el("span", { className: "badge-untested", textContent: " · untested" }));
      list.append(label);
    });
  }

  function syncBoardBoxes() {
    document.querySelectorAll("#board-list input").forEach((box) => {
      box.checked = box.dataset.model === state.model;
    });
  }

  function onBoardPicked(model, box) {
    if (state.running) { box.checked = model === state.model; return; }
    if (model === state.model) { box.checked = true; return; }  // exactly one board stays selected
    state.boardPinned = true;   // an explicit choice outranks the connected board
    rememberCurrentBoard();
    selectBoard(model);
    scheduleSave();
  }

  function selectBoard(model) {
    state.model = model;
    const board = state.byModel[model];
    const prefs = boardPrefs(model);
    syncBoardBoxes();

    const rate = $("rate");
    rate.max = board.max_sample_rate_hz;
    rate.step = board.streaming ? 1 : "any";
    let value = prefs.sample_rate_hz !== undefined ? prefs.sample_rate_hz : Number(rate.value) || 10;
    if (board.sample_rates.length) {
      value = board.sample_rates.reduce((best, r) => (Math.abs(r - value) < Math.abs(best - value) ? r : best));
    }
    rate.value = value;

    const saved = prefs.channels;
    const list = $("channel-list");
    list.replaceChildren();
    for (let index = 0; index < board.channels; index += 1) {
      const box = el("input", { type: "checkbox", checked: saved ? saved.includes(index) : true });
      box.dataset.channel = index;
      box.addEventListener("change", () => { updateVisibility(); scheduleSave(); });
      list.append(el("label", { className: "check" }, [box, el("span", { textContent: `CH${index}` })]));
    }

    let note = board.streaming
      ? `${model}: continuous USB streaming, maximum ${board.max_sample_rate_hz} Hz.\nAvailable rates: ${board.sample_rates.join(", ")} Hz.`
      : `${model}: device ceiling ${board.max_sample_rate_hz} Hz.\nUSB request rate is measured live.`;
    if (board.note) note += `\n${board.note}`;
    $("note").textContent = note;

    buildMetrics();
    resetData();
    buildPlot();
  }

  /* ── metrics + plot ────────────────────────────────────── */
  function channelColor(index) { return state.palette.channels[index] || "#FFFFFF"; }

  function buildMetrics() {
    const board = state.byModel[state.model];
    const grid = $("metrics");
    grid.replaceChildren();
    for (let index = 0; index < board.channels; index += 1) {
      const value = el("div", { className: "value", textContent: NAN_TEXT });
      value.id = `metric-${index}`;
      const card = el("div", { className: "metric" }, [el("div", { className: "name", textContent: `CH${index}  RESISTANCE` }), value]);
      card.id = `card-${index}`;
      grid.append(card);
    }
    updateVisibility();
  }

  function updateVisibility() {
    const active = new Set(activeChannels());
    const count = state.byModel[state.model].channels;
    for (let index = 0; index < count; index += 1) {
      $(`card-${index}`).style.display = active.has(index) ? "" : "none";
    }
    if (state.plot) state.series.forEach((_, i) => state.plot.setSeries(i + 1, { show: active.has(i) }));
  }

  function resetData() {
    const count = state.byModel[state.model].channels;
    state.times = [];
    state.series = Array.from({ length: count }, () => []);
  }

  function buildPlot() {
    const box = $("plot");
    if (state.plot) { state.plot.destroy(); state.plot = null; }
    const count = state.byModel[state.model].channels;
    const c = state.palette.colors;
    const axis = { stroke: c.TEXT, grid: { stroke: c.GRID, width: 1 }, ticks: { stroke: c.LINE, width: 1 } };
    const options = {
      width: Math.max(300, box.clientWidth), height: Math.max(220, box.clientHeight),
      scales: { x: { time: false } },
      axes: [
        { ...axis, label: "Elapsed (s)", labelFont: "12px Segoe UI" },
        { ...axis, label: "Resistance (Ω)", labelFont: "12px Segoe UI", size: 80 },
      ],
      series: [{ label: "t (s)" }].concat(Array.from({ length: count }, (_, i) => ({
        label: `CH${i}`, stroke: channelColor(i), width: 2, spanGaps: false,
        show: activeChannels().includes(i),
      }))),
      legend: { live: false },
    };
    // Built with the data already in hand: uPlot takes the point count from the
    // x array, so [[]] would draw nothing until the next redraw — which is why
    // a palette change during a run used to blank the curves.
    state.plot = new uPlot(options, [state.times].concat(state.series), box);
    redraw();
  }

  function redraw() {
    if (!state.plot) return;
    const windowSeconds = Number($("window").value) || 30;
    const last = state.times.length ? state.times[state.times.length - 1] : 0;
    state.plot.setData([state.times].concat(state.series), false);
    state.plot.setScale("x", { min: Math.max(0, last - windowSeconds), max: Math.max(windowSeconds, last) });
  }

  let redrawQueued = false;
  function queueRedraw() {
    if (redrawQueued) return;
    redrawQueued = true;
    requestAnimationFrame(() => { redrawQueued = false; redraw(); });
  }

  function onBatch(message) {
    const times = message.t;
    if (!Array.isArray(times) || !times.length) return;
    const rows = times.length;
    state.times.push(...times);
    state.series.forEach((column, index) => {
      const incoming = message.ch[String(index)];
      if (incoming) column.push(...incoming); else column.push(...new Array(rows).fill(null));
    });
    const overflow = state.times.length - MAX_POINTS;
    if (overflow > 0) {
      state.times.splice(0, overflow);
      state.series.forEach((column) => column.splice(0, overflow));
    }
    // Every card, not just the keys present: the server omits a column whose
    // samples are all non-finite, and a card left untouched would keep showing
    // the last good reading as if the channel were still measuring.
    const board = state.byModel[state.model];
    for (let index = 0; index < (board ? board.channels : 0); index += 1) {
      const card = $(`metric-${index}`);
      if (!card) continue;
      const column = message.ch[String(index)];
      card.textContent = column
        ? formatResistance(column[rows - 1], state.fullScales[index])
        : NAN_TEXT;
    }
    queueRedraw();
  }

  /* ── palette ───────────────────────────────────────────── */
  function applyPalette(palette) {
    state.palette = palette;
    const root = document.documentElement.style;
    Object.entries(palette.colors).forEach(([role, value]) => root.setProperty(`--${role.toLowerCase()}`, value));
    if (state.model) buildPlot();
  }

  function colorRow(label, value, onChange) {
    const text = el("input", { type: "text", maxLength: 7, value });
    const picker = el("input", { type: "color", value });
    const swatch = (hex) => { text.value = hex; picker.value = hex.toLowerCase(); text.classList.remove("invalid"); };
    text.addEventListener("change", () => {
      const hex = text.value.trim();
      if (HEX.test(hex)) { swatch(hex.toUpperCase()); onChange(hex.toUpperCase()); }
      else { text.classList.add("invalid"); text.value = value; }
    });
    picker.addEventListener("input", () => { swatch(picker.value.toUpperCase()); onChange(picker.value.toUpperCase()); });
    return el("div", { className: "swatch-row" }, [el("span", { className: "name", textContent: label }), text, picker]);
  }

  let paletteTimer = null;
  let palettePatch = null;
  let paletteEpoch = 0;          // bumped by every palette action
  let paletteInFlight = null;    // the save currently on the wire, if any

  /* Patches are merged, not replaced: editing a role colour and a channel colour
     within the debounce window must save both, and a reset must not be undone by
     a patch that was already queued. */
  function pushPalette(patch) {
    const merged = Object.assign({}, palettePatch);
    if (patch.colors) merged.colors = Object.assign({}, merged.colors, patch.colors);
    if (patch.channel_colors) merged.channel_colors = patch.channel_colors;
    palettePatch = merged;
    paletteEpoch += 1;
    clearTimeout(paletteTimer);
    paletteTimer = setTimeout(flushPalette, SAVE_DELAY_MS);
  }

  function takePalettePatch() {
    const patch = palettePatch;
    palettePatch = null;
    clearTimeout(paletteTimer);
    return patch;
  }

  async function flushPalette() {
    const patch = takePalettePatch();
    if (!patch) return;
    const epoch = paletteEpoch;
    const request = post("/api/settings", patch);
    // Kept for the reset handler, which must write after this request lands.
    // Never rejects, so awaiting it cannot raise.
    paletteInFlight = request.catch(() => {});
    try {
      const response = await request;
      // Something newer happened while this was on the wire (a colour edit or a
      // reset): applying this reply would put the old palette back on screen.
      if (epoch === paletteEpoch) applyPalette(response.palette);
    } catch (error) { log(`${stamp()}  ERROR    Palette save failed: ${error.message}`); }
    finally { paletteInFlight = null; }
  }

  function buildPaletteEditor() {
    const colors = $("palette-colors"), channels = $("palette-channels");
    colors.replaceChildren(); channels.replaceChildren();
    COLOR_ROLES.forEach(([role, label]) => {
      colors.append(colorRow(label, state.palette.colors[role], (hex) => {
        state.palette.colors[role] = hex;
        document.documentElement.style.setProperty(`--${role.toLowerCase()}`, hex);
        pushPalette({ colors: { [role]: hex } });
      }));
    });
    for (let index = 0; index < 4; index += 1) {
      channels.append(colorRow(`CH${index}`, state.palette.channels[index], (hex) => {
        const overrides = state.palette.channels.slice(0, 4).map((c, i) => (i === index ? hex : c));
        state.palette.channels[index] = hex;
        pushPalette({ channel_colors: overrides });
      }));
    }
  }

  /* ── connection, start/stop ────────────────────────────── */
  function renderState(info) {
    state.running = !!info.running;
    state.connected = !!info.connected;
    state.fullScales = info.full_scale_ohms || {};
    // Follow the board the server is driving, not the one this page has saved:
    // the server publishes its state before the connect response is delivered,
    // so without this the UI would say "connected" while still holding the old
    // board. Two guards keep that from going too far — a device that reports the
    // same board again is not news, so a deliberate switch on this page stands,
    // and a run in progress follows the board that is actually streaming.
    const detected = state.byModel[info.detected] ? info.detected : null;
    if (!state.connected) {
      state.detected = null;
      state.boardPinned = false;
    } else if (detected && detected !== state.detected) {
      state.detected = detected;
      state.boardPinned = false;
    }
    const target = state.running && state.byModel[info.model] ? info.model : state.detected;
    if (state.connected && !state.boardPinned && state.byModel[target] && target !== state.model) {
      rememberCurrentBoard();
      selectBoard(target);
      scheduleSave();
    }
    $("badge").textContent = info.demo ? "●  DEMO STREAM" : state.connected ? "●  CONNECTED" : "●  DISCONNECTED";
    $("connect").textContent = state.connected ? "Disconnect" : "Connect";
    // Lock only when a request is on the wire (`requestInFlight` guards the
    // double-click). Locking on `state.demo` would hide the connect/disconnect
    // loop in demo mode; locking on `state.running` would hide the disconnect
    // after stopping. The server rejects connect-while-running with 409 anyway.
    $("connect").disabled = false;
    $("start").disabled = state.running || !state.connected;
    $("stop").disabled = !state.running;
    document.querySelectorAll("#board-list input, #channel-list input, #port, #baud, #rate, #refresh, #save")
      .forEach((node) => { node.disabled = state.running; });
    $("status").textContent = state.running ? "Acquiring" : $("status").textContent === "Acquiring" ? "Stopped" : $("status").textContent;
  }

  async function refreshPorts() {
    try {
      const { ports } = await api("/api/ports");
      const select = $("port");
      const previous = select.value;
      select.replaceChildren();
      ports.forEach((port) => select.append(el("option", { value: port.device, textContent: `${port.device} — ${port.description}` })));
      if (!ports.length && state.demo) select.append(el("option", { value: "DEMO", textContent: "DEMO — simulated device" }));
      if ([...select.options].some((o) => o.value === previous)) select.value = previous;
      log(`${stamp()}  INFO     Discovery completed: ports=${ports.length}`);
    } catch (error) { log(`${stamp()}  ERROR    ${error.message}`); }
  }

  // Connect and Start are slow requests (the server configures the device). The
  // buttons are only disabled when the status message comes back, so a second
  // click used to send a second request: Start answered 409 "already running",
  // which then sat in the status bar for the whole run, and a second Connect
  // closed and reopened the port under the first one.
  let requestInFlight = false;

  async function onConnect() {
    if (requestInFlight) return;
    requestInFlight = true;
    try {
      if (state.connected) { await post("/api/disconnect"); return; }
      const result = await post("/api/connect", { port: $("port").value, baudrate: Number($("baud").value) });
      // The board switch itself rides on the status message (see renderState),
      // which arrives before this response does.
      $("status").textContent = `Connected: ${result.detected} on ${$("port").value}`;
    } catch (error) { $("status").textContent = `Error: ${error.message}`; log(`${stamp()}  ERROR    ${error.message}`); }
    finally { requestInFlight = false; }
  }

  async function onStart() {
    if (requestInFlight) return;
    const channels = activeChannels();
    if (!channels.length) { $("status").textContent = "Enable at least one channel."; return; }
    requestInFlight = true;
    try {
      await saveSettings();
      await post("/api/start", { model: state.model, sample_rate_hz: currentRate(), channels });
    } catch (error) { $("status").textContent = `Error: ${error.message}`; log(`${stamp()}  ERROR    ${error.message}`); }
    finally { requestInFlight = false; }
  }

  async function onStop() {
    try { await post("/api/stop"); $("status").textContent = "Stopped"; }
    catch (error) { log(`${stamp()}  ERROR    ${error.message}`); }
  }

  /* ── websocket ─────────────────────────────────────────── */
  function connectSocket() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/ws`);
    state.ws = socket;
    socket.onmessage = (event) => {
      let message;
      try { message = JSON.parse(event.data); }
      catch (error) { log(`${stamp()}  ERROR    Ignored a malformed server message`); return; }
      switch (message.type) {
        case "batch": onBatch(message); break;
        case "status": renderState(message); break;
        case "reset": resetData(); redraw(); document.querySelectorAll(".metric .value").forEach((n) => { n.textContent = NAN_TEXT; }); break;
        case "stats":
          $("rates").textContent = `Target ${message.target.toFixed(1)} Hz   /   Actual ${message.actual.toFixed(1)} Hz   /   Samples ${message.samples.toLocaleString("en-US")}   /   Bad ${message.bad.toLocaleString("en-US")}`;
          break;
        case "error": $("status").textContent = `Error: ${message.message}`; break;
        case "log": log(message.message); break;
        default: break;
      }
    };
    socket.onclose = () => setTimeout(connectSocket, RECONNECT_MS);
  }

  /* Leaving the page cancels the debounce timers, so whatever is still pending
     is sent with keepalive: a change made in the last 400 ms would be lost. */
  function flushPendingSaves() {
    const palette = takePalettePatch();
    if (palette) keepalivePost("/api/settings", palette);
    if (!state.model) return;
    clearTimeout(saveTimer);
    rememberCurrentBoard();
    keepalivePost("/api/settings", settingsPatch());
  }

  function keepalivePost(path, payload) {
    try {
      fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: true,
      }).catch(() => {});
    } catch (_) { /* the page is going away; nothing useful left to do */ }
  }

  function togglePalette() {
    const layout = $("layout");
    const hidden = layout.classList.toggle("palette-hidden");
    $("palette-toggle").textContent = hidden ? "◀" : "▶";
    $("palette-toggle").title = hidden ? "Show color palette" : "Hide color palette";
    if (state.plot) buildPlot();
    scheduleSave();
  }

  /* ── start-up ──────────────────────────────────────────── */
  async function init() {
    const [boards, settings, palette] = await Promise.all([api("/api/boards"), api("/api/settings"), api("/api/palette")]);
    state.boards = boards.boards;
    state.byModel = Object.fromEntries(boards.boards.map((b) => [b.model, b]));
    state.demo = boards.demo;
    state.settings = settings;
    $("baud").value = String(settings.baudrate);
    $("window").value = settings.window_seconds;
    $("rate").value = settings.sample_rate_hz;
    state.palette = palette;
    applyPalette(palette);
    buildPaletteEditor();
    buildBoardList();
    selectBoard(settings.model in state.byModel ? settings.model : state.boards[0].model);
    if (!settings.palette_visible) togglePalette();
    await refreshPorts();
    renderState(await api("/api/state"));

    $("refresh").addEventListener("click", refreshPorts);
    $("connect").addEventListener("click", onConnect);
    $("start").addEventListener("click", onStart);
    $("stop").addEventListener("click", onStop);
    $("save").addEventListener("click", () => { saveSettings(); $("status").textContent = "Settings saved — click Start to apply and acquire"; });
    $("palette-toggle").addEventListener("click", togglePalette);
    $("palette-reset").addEventListener("click", async () => {
      takePalettePatch();   // a queued edit would otherwise be merged back in after the reset
      paletteEpoch += 1;    // and an in-flight save must not restore the old colours
      try {
        if (paletteInFlight) await paletteInFlight;   // write the reset last, so it wins
        applyPalette(await post("/api/palette/reset"));
        buildPaletteEditor();
      } catch (error) { log(`${stamp()}  ERROR    ${error.message}`); }
    });
    $("rate").addEventListener("change", () => {
      const board = state.byModel[state.model];
      if (board.sample_rates.length) {
        const value = currentRate();
        $("rate").value = board.sample_rates.reduce((best, r) => (Math.abs(r - value) < Math.abs(best - value) ? r : best));
      }
      scheduleSave();
    });
    $("window").addEventListener("change", () => { scheduleSave(); queueRedraw(); });
    $("baud").addEventListener("change", scheduleSave);
    window.addEventListener("resize", () => {
      if (state.plot) state.plot.setSize({ width: Math.max(300, $("plot").clientWidth), height: Math.max(220, $("plot").clientHeight) });
    });
    window.addEventListener("beforeunload", flushPendingSaves);
    connectSocket();
  }

  init().catch((error) => { document.body.prepend(el("pre", { textContent: `Failed to start: ${error.message}` })); });
})();
