"use strict";

(function () {
  const DATA_URL = "../results/experiment/replay.json";
  const COURIER_COLORS = ["#1b6b4a", "#b8610a", "#1e4f86", "#8e2f4f"];

  const loadingEl = document.getElementById("loading");
  const errorEl = document.getElementById("error");
  const stageEl = document.getElementById("stage");
  const mapsEl = document.getElementById("maps");
  const legendEl = document.getElementById("legend");
  const statusEl = document.getElementById("status");
  const metaEl = document.getElementById("meta");
  const loadSelect = document.getElementById("load");
  const seedSelect = document.getElementById("seed");
  const playButton = document.getElementById("play");
  const speedSelect = document.getElementById("speed");
  const backButton = document.getElementById("back");
  const forwardButton = document.getElementById("forward");
  const seekInput = document.getElementById("seek");
  const clockEl = document.getElementById("clock");
  const orderSelect = document.getElementById("order");
  const orderSummary = document.getElementById("order-summary");
  const orderCompare = document.getElementById("order-compare");
  const resultsEl = document.getElementById("results");
  const resultsNote = document.getElementById("results-note");
  const metricCards = document.getElementById("metric-cards");
  const metricDiff = document.getElementById("metric-diff");

  let library = null;
  let session = null;
  let panels = [];
  let lastStamp = null;
  let rafId = 0;
  let paintedView = null;
  let orderListKey = null;

  function courierColor(courierId, courierIds) {
    const index = courierIds.indexOf(courierId);
    const slot = index < 0 ? 0 : index;
    return COURIER_COLORS[slot % COURIER_COLORS.length];
  }

  function showDataError(kind, detail) {
    const message = Playback.dataError(kind, detail);
    errorEl.replaceChildren();
    const summary = document.createElement("p");
    summary.textContent = message.summary;
    const command = document.createElement("pre");
    command.textContent = message.command;
    errorEl.append(summary, command);
    errorEl.hidden = false;
    stageEl.hidden = true;
    loadingEl.hidden = true;
  }

  function setStatus(text) {
    statusEl.textContent = text;
    statusEl.hidden = text === "";
  }

  function buildLegend(courierIds) {
    legendEl.replaceChildren();
    const items = [
      { className: "swatch store", label: "Dark store" },
      { className: "swatch waiting", label: "Waiting order" },
      { className: "swatch enroute", label: "Order on a trip" },
      { className: "swatch overdue", label: "Overdue order" },
      { className: "swatch selected", label: "Selected order" },
    ];
    items.forEach(function (item) {
      legendEl.append(legendItem(item.className, item.label));
    });
    courierIds.forEach(function (courierId) {
      const swatch = document.createElement("span");
      swatch.className = "swatch courier";
      swatch.style.borderColor = courierColor(courierId, courierIds);
      const li = document.createElement("li");
      li.append(swatch, document.createTextNode("Courier " + courierId));
      legendEl.append(li);
    });
  }

  function legendItem(className, label) {
    const swatch = document.createElement("span");
    swatch.className = className;
    const li = document.createElement("li");
    li.append(swatch, document.createTextNode(label));
    return li;
  }

  function buildMaps() {
    mapsEl.replaceChildren();
    panels = Playback.STRATEGIES.map(function (spec) {
      const section = document.createElement("section");
      section.className = "map";
      section.style.setProperty("--strategy", spec.color);
      const header = document.createElement("header");
      const title = document.createElement("h2");
      title.textContent = spec.title;
      const time = document.createElement("p");
      time.className = "map-time";
      header.append(title, time);
      const canvas = document.createElement("canvas");
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", spec.title + " map");
      canvas.addEventListener("click", function (event) {
        selectFromCanvas(canvas, event);
      });
      canvas.addEventListener("pointermove", function (event) {
        hoverCanvas(canvas, event);
      });
      const counts = document.createElement("p");
      counts.className = "map-counts";
      section.append(header, canvas, counts);
      mapsEl.append(section);
      return { spec: spec, time: time, canvas: canvas, counts: counts };
    });
  }

  function renderCounts(node, counts) {
    node.replaceChildren();
    [
      ["Queue", counts.queue, false],
      ["Delivered", counts.delivered, false],
      ["Late", counts.late, counts.late > 0],
    ].forEach(function (part) {
      const item = document.createElement("span");
      if (part[2]) {
        item.className = "is-late";
      }
      const label = document.createElement("span");
      label.className = "count-label";
      label.textContent = part[0] + " ";
      const value = document.createElement("span");
      value.className = "count-value";
      value.textContent = String(part[1]);
      item.append(label, value);
      node.append(item);
    });
  }

  function renderResults() {
    const metrics = session.frame.metrics;
    if (!metrics) {
      resultsEl.hidden = true;
      resultsNote.textContent = "";
      metricCards.replaceChildren();
      metricDiff.replaceChildren();
      return;
    }
    resultsEl.hidden = false;
    resultsNote.textContent = Playback.RESULTS_NOTE;
    metricCards.replaceChildren();
    metrics.strategies.forEach(function (item) {
      const card = document.createElement("article");
      card.className = "metric-card";
      const spec = Playback.STRATEGIES.find(function (entry) {
        return entry.id === item.id;
      });
      card.style.setProperty("--strategy", spec.color);
      const title = document.createElement("h3");
      title.textContent = item.title;
      const list = document.createElement("dl");
      Playback.formatStrategyMetrics(item).forEach(function (row) {
        const line = document.createElement("div");
        const term = document.createElement("dt");
        term.textContent = row.label;
        const detail = document.createElement("dd");
        detail.textContent = row.value;
        line.append(term, detail);
        list.append(line);
      });
      card.append(title, list);
      metricCards.append(card);
    });
    const formatted = Playback.formatDifference(metrics.difference);
    metricDiff.replaceChildren();
    const heading = document.createElement("h3");
    heading.textContent = formatted.title;
    const rows = document.createElement("ul");
    rows.className = "diff-rows";
    formatted.rows.forEach(function (row) {
      const item = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = row.label;
      const value = document.createElement("strong");
      value.textContent = row.value;
      item.append(label, value);
      rows.append(item);
    });
    metricDiff.append(heading, rows);
  }

  function fillSelect(select, options, value) {
    select.replaceChildren();
    options.forEach(function (option) {
      const node = document.createElement("option");
      node.value = option.value;
      node.textContent = option.label;
      select.append(node);
    });
    select.value = value;
  }

  function metaText(model) {
    const side = model.areaHalfSideKm * 2;
    const sideText = Number.isInteger(side) ? String(side) : side.toFixed(1);
    const speed = model.speedKmPerMin * 60;
    const speedText = Number.isInteger(speed) ? String(speed) : speed.toFixed(1);
    return (
      model.courierIds.length +
      " couriers · " +
      sideText +
      " km square · " +
      speedText +
      " km/h"
    );
  }

  function prepareCanvas(canvas) {
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) {
      return null;
    }
    const pixels = Playback.canvasPixelSize(rect.width, rect.height, window.devicePixelRatio || 1);
    if (canvas.width !== pixels.width || canvas.height !== pixels.height) {
      canvas.width = pixels.width;
      canvas.height = pixels.height;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(pixels.width / rect.width, 0, 0, pixels.height / rect.height, 0, 0);
    return { ctx: ctx, width: rect.width, height: rect.height };
  }

  function strokePath(ctx, view, points) {
    ctx.beginPath();
    ctx.moveTo(view.toX(points[0].x), view.toY(points[0].y));
    for (let index = 1; index < points.length; index += 1) {
      ctx.lineTo(view.toX(points[index].x), view.toY(points[index].y));
    }
    ctx.stroke();
  }

  function drawGrid(ctx, view, width, height) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, width, height);
    ctx.clip();
    ctx.strokeStyle = "#e4dacc";
    ctx.lineWidth = 1;
    for (let x = Math.ceil(view.minX); x <= Math.floor(view.maxX); x += 1) {
      const px = view.toX(x);
      ctx.beginPath();
      ctx.moveTo(px, 0);
      ctx.lineTo(px, height);
      ctx.stroke();
    }
    for (let y = Math.ceil(view.minY); y <= Math.floor(view.maxY); y += 1) {
      const py = view.toY(y);
      ctx.beginPath();
      ctx.moveTo(0, py);
      ctx.lineTo(width, py);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawServiceSquare(ctx, view, model) {
    const half = model.areaHalfSideKm;
    if (!Number.isFinite(half) || half <= 0) {
      return;
    }
    const x0 = view.toX(model.store.x - half);
    const y0 = view.toY(model.store.y + half);
    const x1 = view.toX(model.store.x + half);
    const y1 = view.toY(model.store.y - half);
    ctx.save();
    ctx.strokeStyle = "#c9bfb0";
    ctx.lineWidth = 1.25;
    ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
    ctx.restore();
  }

  function drawRoute(ctx, view, route, color) {
    ctx.save();
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.2;
    ctx.lineWidth = 7;
    strokePath(ctx, view, route.points);
    ctx.globalAlpha = 1;
    ctx.lineWidth = 2.25;
    strokePath(ctx, view, route.points);
    ctx.restore();
  }

  function drawWaiting(ctx, view, order) {
    ctx.save();
    ctx.fillStyle = order.overdue ? "#8c2f1b" : "#2c2823";
    ctx.beginPath();
    ctx.arc(view.toX(order.x), view.toY(order.y), order.overdue ? 4.2 : 3.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawEnroute(ctx, view, order, color) {
    const x = view.toX(order.x);
    const y = view.toY(order.y);
    ctx.save();
    ctx.fillStyle = "#f3efe6";
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, 4.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    if (order.overdue) {
      ctx.strokeStyle = "#8c2f1b";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(x, y, 6.4, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawStopNumbers(ctx, view, route, color) {
    ctx.save();
    ctx.font = "600 10px 'Avenir Next', 'Segoe UI', sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    route.stops.forEach(function (stop) {
      const x = view.toX(stop.x) + 7;
      const y = view.toY(stop.y) - 7;
      const label = String(stop.sequence);
      ctx.lineWidth = 3;
      ctx.strokeStyle = "#f3efe6";
      ctx.strokeText(label, x, y);
      ctx.fillStyle = color;
      ctx.fillText(label, x, y);
    });
    ctx.restore();
  }

  function drawSelection(ctx, view, marker) {
    const x = view.toX(marker.x);
    const y = view.toY(marker.y);
    ctx.save();
    if (marker.delivered) {
      ctx.fillStyle = "#8a5a00";
      ctx.beginPath();
      ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.lineWidth = 2;
    ctx.strokeStyle = "#fffdf8";
    ctx.beginPath();
    ctx.arc(x, y, 8, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = "#8a5a00";
    ctx.beginPath();
    ctx.arc(x, y, 10.5, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  function drawStore(ctx, view, store) {
    const x = view.toX(store.x);
    const y = view.toY(store.y);
    const size = 11;
    ctx.save();
    ctx.fillStyle = "#3a241c";
    ctx.strokeStyle = "#f7f3eb";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.rect(x - size / 2, y - size / 2, size, size);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  function drawCourierGlyph(ctx, x, y, label, color) {
    ctx.save();
    ctx.font = "600 11px 'Avenir Next', 'Segoe UI', sans-serif";
    if (label.length === 1) {
      ctx.fillStyle = "#fffdf8";
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(x, y, 8, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    } else {
      const width = ctx.measureText(label).width + 12;
      const height = 16;
      ctx.fillStyle = "#fffdf8";
      ctx.strokeStyle = "#243027";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.rect(x - width / 2, y - height / 2, width, height);
      ctx.fill();
      ctx.stroke();
    }
    ctx.fillStyle = "#1c1915";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x, y + 0.5);
    ctx.restore();
  }

  function drawCouriers(ctx, view, couriers, courierIds) {
    const groups = new Map();
    couriers.forEach(function (courier) {
      const key = courier.x.toFixed(6) + "," + courier.y.toFixed(6);
      if (!groups.has(key)) {
        groups.set(key, []);
      }
      groups.get(key).push(courier);
    });
    groups.forEach(function (group) {
      group.sort(function (left, right) {
        return left.id - right.id;
      });
      const x = view.toX(group[0].x);
      const y = view.toY(group[0].y);
      if (group.length === 1) {
        drawCourierGlyph(ctx, x, y, String(group[0].id), courierColor(group[0].id, courierIds));
      } else {
        drawCourierGlyph(
          ctx,
          x,
          y,
          group
            .map(function (courier) {
              return String(courier.id);
            })
            .join(" "),
          "#243027",
        );
      }
    });
  }

  function drawScaleBar(ctx, view, width, height) {
    const px = view.scale;
    if (px < 20 || px > width * 0.46) {
      return;
    }
    const x = 12;
    const y = height - 12;
    ctx.save();
    ctx.strokeStyle = "#3a342c";
    ctx.fillStyle = "#3a342c";
    ctx.lineWidth = 1.5;
    ctx.lineCap = "butt";
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + px, y);
    ctx.moveTo(x, y - 3);
    ctx.lineTo(x, y + 3);
    ctx.moveTo(x + px, y - 3);
    ctx.lineTo(x + px, y + 3);
    ctx.stroke();
    ctx.font = "11px 'Avenir Next', 'Segoe UI', sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.fillText("1 km", x, y - 4);
    ctx.restore();
  }

  function drawMap(prepared, view, model, panel) {
    const ctx = prepared.ctx;
    const width = prepared.width;
    const height = prepared.height;
    const dx = (width - view.width) / 2;
    const dy = (height - view.height) / 2;
    const placed = {
      scale: view.scale,
      minX: view.minX,
      maxX: view.maxX,
      minY: view.minY,
      maxY: view.maxY,
      toX: function (x) {
        return view.toX(x) + dx;
      },
      toY: function (y) {
        return view.toY(y) + dy;
      },
    };
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#f3efe6";
    ctx.fillRect(0, 0, width, height);
    drawGrid(ctx, placed, width, height);
    drawServiceSquare(ctx, placed, model);
    panel.routes.forEach(function (route) {
      const color = courierColor(route.courierId, model.courierIds);
      drawRoute(ctx, placed, route, color);
      drawStopNumbers(ctx, placed, route, color);
    });
    panel.orders.forEach(function (order) {
      if (order.state === "waiting") {
        drawWaiting(ctx, placed, order);
      }
    });
    panel.orders.forEach(function (order) {
      if (order.state === "enroute") {
        drawEnroute(ctx, placed, order, courierColor(order.courierId, model.courierIds));
      }
    });
    drawStore(ctx, placed, model.store);
    drawCouriers(ctx, placed, panel.couriers, model.courierIds);
    if (panel.selection) {
      drawSelection(ctx, placed, panel.selection);
    }
    drawScaleBar(ctx, placed, width, height);
  }

  function formatMin(value) {
    return value.toFixed(1);
  }

  function hitTargets(panel) {
    const targets = panel.orders.slice();
    if (panel.selection && panel.selection.delivered) {
      targets.push(panel.selection);
    }
    return targets;
  }

  function canvasPoint(canvas, event) {
    const rect = canvas.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  }

  function orderAtEvent(canvas, event) {
    if (!session || !paintedView) {
      return null;
    }
    const panel = panels.find(function (item) {
      return item.canvas === canvas;
    });
    if (!panel || !panel.box || !panel.framePanel) {
      return null;
    }
    const point = canvasPoint(canvas, event);
    return Playback.orderAtCanvasPoint(
      paintedView,
      panel.box.width,
      panel.box.height,
      hitTargets(panel.framePanel),
      point.x,
      point.y,
      12,
    );
  }

  function selectFromCanvas(canvas, event) {
    const orderId = orderAtEvent(canvas, event);
    if (orderId === null) {
      return;
    }
    session = Playback.reduce(session, { type: "selectOrder", orderId: orderId });
    afterControl();
  }

  function hoverCanvas(canvas, event) {
    const orderId = orderAtEvent(canvas, event);
    canvas.style.cursor = orderId === null ? "default" : "pointer";
  }

  function syncOrderControl() {
    const ready = Playback.readyOrderIds(session.model, session.timeMin);
    const selected = session.selectedOrderId;
    const ids = ready.slice();
    if (selected !== null && ids.indexOf(selected) < 0) {
      ids.push(selected);
      ids.sort(function (left, right) {
        return left - right;
      });
    }
    const key = ids.join(",");
    if (orderListKey !== key) {
      orderListKey = key;
      fillSelect(
        orderSelect,
        [{ value: "", label: "None" }].concat(
          ids.map(function (id) {
            return { value: String(id), label: "Order " + id };
          }),
        ),
        selected === null ? "" : String(selected),
      );
      return;
    }
    const value = selected === null ? "" : String(selected);
    if (orderSelect.value !== value) {
      orderSelect.value = value;
    }
  }

  function renderInspector() {
    syncOrderControl();
    const selected = session.selectedOrderId;
    if (selected === null) {
      orderSummary.textContent = "Select an order on a map or by ID.";
      orderCompare.hidden = true;
      orderCompare.replaceChildren();
      return;
    }
    const info = Playback.orderInspection(session.model, selected, session.timeMin);
    if (!info.ready) {
      orderSummary.textContent = "Order " + selected + " is not ready.";
      orderCompare.hidden = true;
      orderCompare.replaceChildren();
      return;
    }
    orderSummary.textContent =
      "Order " + selected + " · deadline " + formatMin(info.deadlineMin) + " min";
    orderCompare.hidden = false;
    orderCompare.replaceChildren();
    info.strategies.forEach(function (item) {
      const card = document.createElement("li");
      const late = item.status === "Delivered late";
      card.className = "compare-card" + (item.overdue || late ? " overdue" : "");
      card.style.setProperty("--strategy", Playback.STRATEGIES.find(function (spec) {
        return spec.id === item.id;
      }).color);
      const title = document.createElement("h3");
      title.textContent = item.title;
      const status = document.createElement("p");
      status.className = "compare-status";
      status.textContent = item.status;
      const times = document.createElement("p");
      times.className = "compare-times";
      if (item.deliveryMin === null) {
        times.textContent = "Queue wait " + formatMin(item.waitingMin) + " min";
      } else {
        times.textContent =
          "Delivered at " +
          formatMin(item.deliveryMin) +
          " min · queue wait " +
          formatMin(item.waitingMin) +
          " min";
      }
      card.append(title, status, times);
      orderCompare.append(card);
    });
  }

  function paint() {
    if (!session) {
      return;
    }
    const clock = Playback.formatClock(session.timeMin, session.endMin);
    clockEl.textContent = clock;
    seekInput.max = String(Playback.SLIDER_STEPS);
    seekInput.value = String(Playback.sliderValue(session.timeMin, session.endMin));
    seekInput.setAttribute("aria-valuetext", clock);
    playButton.textContent = session.playing ? "Pause" : "Play";
    playButton.setAttribute("aria-pressed", session.playing ? "true" : "false");
    speedSelect.value = String(session.speed);
    metaEl.textContent = metaText(session.model);
    renderInspector();
    renderResults();
    const frame = session.frame;
    const prepared = [];
    panels.forEach(function (panel, index) {
      panel.time.textContent = frame.timeMin.toFixed(1) + " min";
      panel.framePanel = frame.panels[index];
      renderCounts(panel.counts, frame.panels[index].counts);
      const size = prepareCanvas(panel.canvas);
      if (size) {
        panel.box = { width: size.width, height: size.height };
        prepared.push({ draw: size, panel: frame.panels[index] });
      }
    });
    if (prepared.length !== panels.length) {
      paintedView = null;
      return;
    }
    const shared = Playback.sharedMapSize(
      prepared.map(function (item) {
        return { width: item.draw.width, height: item.draw.height };
      }),
    );
    const view = Playback.mapView(session.model, shared.width, shared.height);
    view.width = shared.width;
    view.height = shared.height;
    paintedView = view;
    prepared.forEach(function (item) {
      drawMap(item.draw, view, session.model, item.panel);
    });
    if (session.playing) {
      startLoop();
    }
  }

  function loop(stamp) {
    if (!session || !session.playing) {
      rafId = 0;
      lastStamp = null;
      return;
    }
    if (lastStamp !== null) {
      const dt = Math.min(0.1, (stamp - lastStamp) / 1000);
      session = Playback.reduce(session, { type: "tick", dtSec: dt });
    }
    lastStamp = stamp;
    paint();
    if (session.playing) {
      rafId = requestAnimationFrame(loop);
    } else {
      rafId = 0;
      lastStamp = null;
    }
  }

  function startLoop() {
    if (rafId) {
      return;
    }
    lastStamp = null;
    rafId = requestAnimationFrame(loop);
  }

  function afterControl() {
    lastStamp = null;
    paint();
    if (session.playing) {
      startLoop();
    }
  }

  function onSelectionChange() {
    const previous = session.model;
    try {
      const model = Playback.findCase(library, loadSelect.value, Number(seedSelect.value));
      if (model === previous) {
        return;
      }
      session = Playback.reduce(session, { type: "replaceCase", model });
      orderListKey = null;
      buildLegend(model.courierIds);
      setStatus("");
      afterControl();
    } catch (error) {
      loadSelect.value = previous.level;
      seedSelect.value = String(previous.seed);
      setStatus(error.message);
    }
  }

  function bindControls() {
    document.getElementById("controls").addEventListener("submit", function (event) {
      event.preventDefault();
    });
    loadSelect.addEventListener("change", onSelectionChange);
    seedSelect.addEventListener("change", onSelectionChange);
    playButton.addEventListener("click", function () {
      session = Playback.reduce(session, { type: session.playing ? "pause" : "play" });
      afterControl();
    });
    speedSelect.addEventListener("change", function () {
      session = Playback.reduce(session, { type: "speed", speed: Number(speedSelect.value) });
      paint();
    });
    backButton.addEventListener("click", function () {
      session = Playback.reduce(session, { type: "step", minutes: -1 });
      afterControl();
    });
    forwardButton.addEventListener("click", function () {
      session = Playback.reduce(session, { type: "step", minutes: 1 });
      afterControl();
    });
    seekInput.addEventListener("input", function () {
      session = Playback.reduce(session, {
        type: "seek",
        timeMin: Playback.timeFromSlider(seekInput.value, session.endMin),
      });
      afterControl();
    });
    orderSelect.addEventListener("change", function () {
      session = Playback.reduce(session, {
        type: "selectOrder",
        orderId: orderSelect.value === "" ? null : Number(orderSelect.value),
      });
      afterControl();
    });
  }

  function showLibrary(data) {
    library = Playback.prepareDocument(data);
    const initial = library.cases.find(model => model.level === "peak" && model.seed === 2);
    session = Playback.createPlayback(initial || library.cases[0]);
    if (initial) {
      session = Playback.reduce(session, { type: "seek", timeMin: initial.horizonMin / 2 });
    }
    const levels = [];
    library.cases.forEach(function (model) {
      if (!levels.some(function (item) { return item.value === model.level; })) {
        levels.push({
          value: model.level,
          label: Playback.levelLabel(model.level, model.intensityPerHour),
        });
      }
    });
    const seeds = Array.from(
      new Set(
        library.cases.map(function (model) {
          return model.seed;
        }),
      ),
    ).sort(function (left, right) {
      return left - right;
    });
    fillSelect(loadSelect, levels, session.model.level);
    fillSelect(
      seedSelect,
      seeds.map(function (seed) {
        return { value: String(seed), label: "Seed " + seed };
      }),
      String(session.model.seed),
    );
    speedSelect.value = String(session.speed);
    buildMaps();
    buildLegend(session.model.courierIds);
    bindControls();
    loadingEl.hidden = true;
    errorEl.hidden = true;
    stageEl.hidden = false;
    requestAnimationFrame(paint);
  }

  async function load() {
    let response;
    try {
      response = await fetch(DATA_URL, { cache: "no-store" });
    } catch (error) {
      showDataError("missing");
      return;
    }
    if (!response.ok) {
      showDataError("missing");
      return;
    }
    const text = await response.text();
    let data;
    try {
      data = JSON.parse(text);
    } catch (error) {
      showDataError("parse");
      return;
    }
    try {
      showLibrary(data);
    } catch (error) {
      if (error.code === "schema") {
        showDataError("schema");
      } else {
        showDataError("invalid", error.message);
      }
    }
  }

  const resize = new ResizeObserver(function () {
    paint();
  });
  resize.observe(mapsEl);
  window.addEventListener("resize", paint);
  load();
})();
