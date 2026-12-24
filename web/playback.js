"use strict";

/*
 * Playback for courier-batching-replay-v1.
 *
 * Queue membership and courier positions follow courier_batching.replay:
 * an order is waiting while ready_min <= t < depart_min, and a courier rides
 * the straight legs of the latest trip that contains t. Seeking only changes
 * the clock. Every frame is derived from the case, the clock, and the selected
 * order. An order that is not ready yet contributes no location, deadline, or
 * delivery time. A new stream clears the selection.
 *
 * Delivered and late counts use arrivals at or before t. A late delivery is an
 * arrival after the deadline, so an overdue order still on the map is not late
 * yet. Final metrics use the whole run through the last return on every
 * strategy. Decision time averages every logged decision, including waits.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  root.Playback = api;
})(globalThis, function () {
  const STRATEGIES = [
    { id: "greedy", title: "Greedy", color: "#1f6b4a" },
    { id: "hungarian", title: "Hungarian", color: "#1f4e79" },
    { id: "cp_sat_singles", title: "CP-SAT singles", color: "#8c3b16" },
    { id: "cp_sat_pairs", title: "CP-SAT pairs", color: "#5c3d78" },
  ];
  const STRATEGY_IDS = STRATEGIES.map(function (item) {
    return item.id;
  });
  const SLIDER_STEPS = 100000;
  const GENERATE_COMMAND =
    "uv run --locked --python 3.12 python -m courier_batching.runs --output results/experiment";
  const SERVE_COMMAND = "python3 -m http.server 8000 --bind 127.0.0.1";
  const RESULTS_NOTE =
    "Measured through the last return across all four strategies.";
  const DIFFERENCE_TITLE = "CP-SAT pairs − singles";

  function fail(code, message) {
    const error = new Error(message);
    error.code = code;
    throw error;
  }

  function asFinite(name, value) {
    if (typeof value !== "number" || !Number.isFinite(value)) {
      throw new Error(name + " must be a finite number");
    }
    return value;
  }

  function asInt(name, value) {
    if (typeof value !== "number" || !Number.isInteger(value)) {
      throw new Error(name + " must be an integer");
    }
    return value;
  }

  function dataError(kind, detail) {
    const command = GENERATE_COMMAND + "\n" + SERVE_COMMAND;
    if (kind === "missing") {
      return {
        summary:
          "The playback file is not available at results/experiment/replay.json. Serve the repository root and open web/index.html. Generate the file from the repository root if it is not there yet.",
        command: command,
      };
    }
    if (kind === "schema") {
      return {
        summary:
          "results/experiment/replay.json is not a courier-batching-replay-v1 file. Regenerate it from the repository root and reload this page.",
        command: command,
      };
    }
    if (kind === "parse") {
      return {
        summary:
          "results/experiment/replay.json could not be read as JSON. Regenerate it from the repository root and reload this page.",
        command: command,
      };
    }
    const lead = detail
      ? detail
      : "results/experiment/replay.json could not be used.";
    return {
      summary:
        lead +
        " Regenerate results/experiment/replay.json from the repository root and reload this page.",
      command: command,
    };
  }

  function readOrder(raw) {
    if (!raw || typeof raw !== "object") {
      fail("invalid", "An order in the replay file is missing.");
    }
    return {
      id: asInt("order_id", raw.order_id),
      x: asFinite("x_km", raw.x_km),
      y: asFinite("y_km", raw.y_km),
      readyMin: asFinite("ready_min", raw.ready_min),
      deadlineMin: asFinite("deadline_min", raw.deadline_min),
    };
  }

  function readDecisions(raw) {
    if (!raw || !Object.prototype.hasOwnProperty.call(raw, "decisions")) {
      return [];
    }
    if (!Array.isArray(raw.decisions)) {
      fail("invalid", "A strategy log has no decisions.");
    }
    return raw.decisions.map(function (decision) {
      if (!decision || typeof decision !== "object") {
        fail("invalid", "A decision in the replay file is missing.");
      }
      if (typeof decision.wait !== "boolean") {
        fail("invalid", "A decision has no wait flag.");
      }
      const computationSec = asFinite("computation_sec", decision.computation_sec);
      if (computationSec < 0) {
        fail("invalid", "computation_sec must be nonnegative");
      }
      return {
        timeMin: asFinite("time_min", decision.time_min),
        computationSec: computationSec,
        wait: decision.wait,
      };
    });
  }

  function indexStrategy(raw, ordersById, courierIds) {
    if (!raw || !Array.isArray(raw.trips)) {
      fail("invalid", "A strategy log has no trips.");
    }
    const depart = new Map();
    const arrival = new Map();
    const tripByOrder = new Map();
    const byCourier = new Map();
    courierIds.forEach(function (courierId) {
      byCourier.set(courierId, []);
    });
    const trips = raw.trips.map(function (trip) {
      if (!trip || !Array.isArray(trip.stops) || trip.stops.length < 1) {
        fail("invalid", "A trip has no stops.");
      }
      const courierId = asInt("courier_id", trip.courier_id);
      if (!byCourier.has(courierId)) {
        fail("invalid", "Trip courier " + courierId + " is not in the fleet.");
      }
      const departMin = asFinite("depart_min", trip.depart_min);
      const returnMin = asFinite("return_min", trip.return_min);
      const stops = trip.stops.map(function (stop) {
        const orderId = asInt("order_id", stop.order_id);
        if (!ordersById.has(orderId)) {
          fail("invalid", "Trip stop " + orderId + " is not an order.");
        }
        if (depart.has(orderId)) {
          fail("invalid", "Order " + orderId + " departs more than once.");
        }
        const arrivalMin = asFinite("arrival_min", stop.arrival_min);
        depart.set(orderId, departMin);
        arrival.set(orderId, arrivalMin);
        return { orderId: orderId, arrivalMin: arrivalMin };
      });
      const indexed = {
        courierId: courierId,
        departMin: departMin,
        returnMin: returnMin,
        stops: stops,
      };
      stops.forEach(function (stop) {
        tripByOrder.set(stop.orderId, indexed);
      });
      byCourier.get(courierId).push(indexed);
      return indexed;
    });
    ordersById.forEach(function (_order, orderId) {
      if (!depart.has(orderId)) {
        fail("invalid", "Order " + orderId + " has no departure.");
      }
    });
    return {
      trips: trips,
      depart: depart,
      arrival: arrival,
      tripByOrder: tripByOrder,
      byCourier: byCourier,
      decisions: readDecisions(raw),
    };
  }

  function prepareCase(raw) {
    if (!raw || typeof raw !== "object") {
      fail("invalid", "A replay case is missing.");
    }
    if (typeof raw.level !== "string" || raw.level === "") {
      fail("invalid", "A replay case has no load name.");
    }
    if (!Array.isArray(raw.orders)) {
      fail("invalid", "A replay case has no orders.");
    }
    const orders = raw.orders.map(readOrder);
    const ids = new Set(orders.map(function (order) {
      return order.id;
    }));
    if (ids.size !== orders.length) {
      fail("invalid", "Order ids repeat in a replay case.");
    }
    const ordersById = new Map(orders.map(function (order) {
      return [order.id, order];
    }));
    if (!Array.isArray(raw.courier_ids) || raw.courier_ids.length < 1) {
      fail("invalid", "A replay case has no couriers.");
    }
    const courierIds = raw.courier_ids.map(function (courierId) {
      return asInt("courier_id", courierId);
    });
    if (new Set(courierIds).size !== courierIds.length) {
      fail("invalid", "Courier ids repeat in a replay case.");
    }
    if (!raw.strategies || typeof raw.strategies !== "object") {
      fail("invalid", "A replay case has no strategies.");
    }
    const strategies = new Map();
    STRATEGY_IDS.forEach(function (id) {
      if (!Object.prototype.hasOwnProperty.call(raw.strategies, id)) {
        fail("invalid", "Strategy " + id + " is missing from a replay case.");
      }
      strategies.set(id, indexStrategy(raw.strategies[id], ordersById, courierIds));
    });
    return {
      level: raw.level,
      seed: asInt("seed", raw.seed),
      intensityPerHour: asFinite("intensity_per_hour", raw.intensity_per_hour),
      horizonMin: asFinite("horizon_min", raw.horizon_min),
      areaHalfSideKm: asFinite("area_half_side_km", raw.area_half_side_km),
      speedKmPerMin: asFinite("speed_km_per_min", raw.speed_km_per_min),
      store: {
        x: asFinite("darkstore_x_km", raw.darkstore_x_km),
        y: asFinite("darkstore_y_km", raw.darkstore_y_km),
      },
      courierIds: courierIds,
      orders: orders,
      ordersById: ordersById,
      strategies: strategies,
    };
  }

  function prepareDocument(data) {
    if (!data || data.schema !== "courier-batching-replay-v1") {
      fail("schema", "unsupported replay schema");
    }
    if (!Array.isArray(data.cases) || data.cases.length < 1) {
      fail("invalid", "The replay file has no cases.");
    }
    return {
      schema: data.schema,
      cases: data.cases.map(prepareCase),
    };
  }

  function findCase(document, level, seed) {
    const knownSeed = asInt("seed", seed);
    const matches = document.cases.filter(function (item) {
      return item.level === level && item.seed === knownSeed;
    });
    if (matches.length !== 1) {
      fail(
        "missing-case",
        "No replay case for load " + level + " and seed " + knownSeed + ".",
      );
    }
    return matches[0];
  }

  function strategyLog(model, strategy) {
    const log = model.strategies.get(strategy);
    if (!log) {
      throw new Error("unknown strategy " + strategy);
    }
    return log;
  }

  function queueAt(model, strategy, timeMin) {
    const moment = asFinite("time_min", timeMin);
    const depart = strategyLog(model, strategy).depart;
    const queued = [];
    model.orders.forEach(function (order) {
      if (order.readyMin <= moment && moment < depart.get(order.id)) {
        queued.push(order);
      }
    });
    queued.sort(function (left, right) {
      return left.readyMin - right.readyMin || left.id - right.id;
    });
    return queued.map(function (order) {
      return order.id;
    });
  }

  function departureMin(model, strategy, orderId) {
    return strategyLog(model, strategy).depart.get(orderId);
  }

  function activeTrip(log, courierId, timeMin) {
    let chosen = null;
    const trips = log.byCourier.get(courierId) || [];
    trips.forEach(function (trip) {
      if (trip.departMin <= timeMin && timeMin <= trip.returnMin) {
        if (chosen === null || trip.departMin > chosen.departMin) {
          chosen = trip;
        }
      }
    });
    return chosen;
  }

  function positionOnTrip(trip, timeMin, model) {
    const points = [{ x: model.store.x, y: model.store.y }];
    const times = [trip.departMin];
    trip.stops.forEach(function (stop) {
      const order = model.ordersById.get(stop.orderId);
      points.push({ x: order.x, y: order.y });
      times.push(stop.arrivalMin);
    });
    points.push({ x: model.store.x, y: model.store.y });
    times.push(trip.returnMin);
    let chosen = -1;
    for (let index = 0; index < times.length - 1; index += 1) {
      const start = times[index];
      const end = times[index + 1];
      if (end < start) {
        throw new Error("trip times go backwards");
      }
      if (start <= timeMin && timeMin <= end) {
        chosen = index;
      }
    }
    if (chosen < 0) {
      throw new Error("time is outside the trip");
    }
    const start = times[chosen];
    const end = times[chosen + 1];
    const origin = points[chosen];
    const destination = points[chosen + 1];
    if (end === start) {
      return { x: destination.x, y: destination.y };
    }
    const fraction = (timeMin - start) / (end - start);
    return {
      x: origin.x + fraction * (destination.x - origin.x),
      y: origin.y + fraction * (destination.y - origin.y),
    };
  }

  function courierPositions(model, strategy, timeMin) {
    const moment = asFinite("time_min", timeMin);
    const log = strategyLog(model, strategy);
    const positions = new Map();
    model.courierIds.forEach(function (courierId) {
      const trip = activeTrip(log, courierId, moment);
      if (trip === null) {
        positions.set(courierId, { x: model.store.x, y: model.store.y });
      } else {
        positions.set(courierId, positionOnTrip(trip, moment, model));
      }
    });
    return positions;
  }

  function activeRoutes(model, strategy, timeMin) {
    const log = strategyLog(model, strategy);
    const routes = [];
    model.courierIds.forEach(function (courierId) {
      const trip = activeTrip(log, courierId, timeMin);
      if (trip === null) {
        return;
      }
      const points = [{ x: model.store.x, y: model.store.y }];
      const stops = trip.stops.map(function (stop, index) {
        const order = model.ordersById.get(stop.orderId);
        points.push({ x: order.x, y: order.y });
        return {
          orderId: stop.orderId,
          x: order.x,
          y: order.y,
          sequence: index + 1,
        };
      });
      points.push({ x: model.store.x, y: model.store.y });
      routes.push({ courierId: courierId, points: points, stops: stops });
    });
    return routes;
  }

  function strategyView(model, spec, order, timeMin) {
    const log = strategyLog(model, spec.id);
    const arrival = log.arrival.get(order.id);
    const depart = log.depart.get(order.id);
    const delivered = timeMin >= arrival;
    const overdue = !delivered && timeMin > order.deadlineMin;
    let phase = "enroute";
    if (delivered) {
      phase = "delivered";
    } else if (timeMin < depart) {
      phase = "waiting";
    }
    let courierId = null;
    let stopIndex = null;
    let stopCount = null;
    if (phase === "enroute") {
      const trip = log.tripByOrder.get(order.id);
      courierId = trip.courierId;
      stopCount = trip.stops.length;
      stopIndex =
        trip.stops.findIndex(function (stop) {
          return stop.orderId === order.id;
        }) + 1;
    }
    let status = "Waiting";
    if (phase === "delivered") {
      status = arrival > order.deadlineMin ? "Delivered late" : "Delivered";
    } else if (phase === "waiting") {
      status = overdue ? "Waiting, overdue" : "Waiting";
    } else {
      status = "Courier " + courierId + ", stop " + stopIndex + " of " + stopCount;
      if (overdue) {
        status += ", overdue";
      }
    }
    return {
      id: spec.id,
      title: spec.title,
      status: status,
      phase: phase,
      overdue: overdue,
      delivered: delivered,
      waitingMin: Math.min(depart, timeMin) - order.readyMin,
      deliveryMin: delivered ? arrival : null,
      courierId: courierId,
      stopIndex: stopIndex,
      stopCount: stopCount,
    };
  }

  function orderInspection(model, orderId, timeMin) {
    const id = asInt("order_id", orderId);
    const order = model.ordersById.get(id);
    if (!order) {
      throw new Error("unknown order " + id);
    }
    const time = clampTime(timeMin, latestReturnMin(model));
    if (time < order.readyMin) {
      return { id: id, ready: false };
    }
    return {
      id: id,
      ready: true,
      x: order.x,
      y: order.y,
      readyMin: order.readyMin,
      deadlineMin: order.deadlineMin,
      strategies: STRATEGIES.map(function (spec) {
        return strategyView(model, spec, order, time);
      }),
    };
  }

  function readyOrderIds(model, timeMin) {
    const time = clampTime(timeMin, latestReturnMin(model));
    const ids = [];
    model.orders.forEach(function (order) {
      if (order.readyMin <= time) {
        ids.push(order.id);
      }
    });
    ids.sort(function (left, right) {
      return left - right;
    });
    return ids;
  }

  function selectionMarker(model, spec, orderId, timeMin) {
    if (orderId === null || orderId === undefined) {
      return null;
    }
    const info = orderInspection(model, orderId, timeMin);
    if (!info.ready) {
      return null;
    }
    for (let index = 0; index < info.strategies.length; index += 1) {
      const view = info.strategies[index];
      if (view.id === spec.id) {
        return {
          id: info.id,
          x: info.x,
          y: info.y,
          state: view.phase,
          overdue: view.overdue,
          delivered: view.delivered,
          courierId: view.courierId,
          stopIndex: view.stopIndex,
        };
      }
    }
    return null;
  }

  function panelAt(model, spec, timeMin, selectedOrderId) {
    const log = strategyLog(model, spec.id);
    const positions = courierPositions(model, spec.id, timeMin);
    const couriers = model.courierIds.map(function (courierId) {
      const point = positions.get(courierId);
      return { id: courierId, x: point.x, y: point.y };
    });
    const orders = [];
    model.orders.forEach(function (order) {
      const arrival = log.arrival.get(order.id);
      if (order.readyMin <= timeMin && timeMin < arrival) {
        const view = strategyView(model, spec, order, timeMin);
        orders.push({
          id: order.id,
          x: order.x,
          y: order.y,
          state: view.phase === "waiting" ? "waiting" : "enroute",
          overdue: view.overdue,
          courierId: view.courierId,
          stopIndex: view.stopIndex,
        });
      }
    });
    orders.sort(function (left, right) {
      return left.id - right.id;
    });
    return {
      id: spec.id,
      title: spec.title,
      color: spec.color,
      queue: queueAt(model, spec.id, timeMin),
      counts: deliveryCounts(model, spec.id, timeMin),
      couriers: couriers,
      routes: activeRoutes(model, spec.id, timeMin),
      orders: orders,
      selection: selectionMarker(model, spec, selectedOrderId, timeMin),
    };
  }

  function deliveryCounts(model, strategy, timeMin) {
    const moment = asFinite("time_min", timeMin);
    const arrival = strategyLog(model, strategy).arrival;
    let delivered = 0;
    let late = 0;
    model.orders.forEach(function (order) {
      const arrivalMin = arrival.get(order.id);
      if (arrivalMin <= moment) {
        delivered += 1;
        if (arrivalMin > order.deadlineMin) {
          late += 1;
        }
      }
    });
    return {
      queue: queueAt(model, strategy, moment).length,
      delivered: delivered,
      late: late,
    };
  }

  function strategyMetrics(model, strategyId) {
    const spec = STRATEGIES.find(function (item) {
      return item.id === strategyId;
    });
    if (!spec) {
      throw new Error("unknown strategy " + strategyId);
    }
    const log = strategyLog(model, strategyId);
    const orderCount = model.orders.length;
    let lateCount = 0;
    let readyToDeliveryMin = 0;
    let distanceKm = 0;
    log.trips.forEach(function (trip) {
      distanceKm += (trip.returnMin - trip.departMin) * model.speedKmPerMin;
      trip.stops.forEach(function (stop) {
        const order = model.ordersById.get(stop.orderId);
        readyToDeliveryMin += stop.arrivalMin - order.readyMin;
        if (stop.arrivalMin > order.deadlineMin) {
          lateCount += 1;
        }
      });
    });
    let computationSec = 0;
    log.decisions.forEach(function (decision) {
      computationSec += decision.computationSec;
    });
    return {
      id: spec.id,
      title: spec.title,
      latePercent: orderCount === 0 ? 0 : (100 * lateCount) / orderCount,
      meanReadyToDeliveryMin: orderCount === 0 ? 0 : readyToDeliveryMin / orderCount,
      kmPerOrder: orderCount === 0 ? 0 : distanceKm / orderCount,
      meanDecisionMs:
        log.decisions.length === 0 ? 0 : (1000 * computationSec) / log.decisions.length,
    };
  }

  function finalMetrics(model) {
    const strategies = STRATEGIES.map(function (spec) {
      return strategyMetrics(model, spec.id);
    });
    const byId = new Map(strategies.map(function (item) {
      return [item.id, item];
    }));
    const pairs = byId.get("cp_sat_pairs");
    const singles = byId.get("cp_sat_singles");
    return {
      strategies: strategies,
      difference: {
        title: DIFFERENCE_TITLE,
        latePercentagePoints: pairs.latePercent - singles.latePercent,
        meanReadyToDeliveryMin: pairs.meanReadyToDeliveryMin - singles.meanReadyToDeliveryMin,
        kmPerOrder: pairs.kmPerOrder - singles.kmPerOrder,
        meanDecisionMs: pairs.meanDecisionMs - singles.meanDecisionMs,
      },
    };
  }

  function signedFixed(value, digits) {
    const numeric = asFinite("value", value);
    const rounded = Number(numeric.toFixed(digits));
    const body = Math.abs(rounded).toFixed(digits);
    if (rounded > 0) {
      return "+" + body;
    }
    if (rounded < 0) {
      return "−" + body;
    }
    return body;
  }

  function formatCounts(counts) {
    return (
      "Queue " + counts.queue +
      " · Delivered " + counts.delivered +
      " · Late " + counts.late
    );
  }

  function formatStrategyMetrics(metrics) {
    return [
      { label: "Late", value: metrics.latePercent.toFixed(2) + "%" },
      { label: "Ready to delivery", value: metrics.meanReadyToDeliveryMin.toFixed(2) + " min" },
      { label: "Distance", value: metrics.kmPerOrder.toFixed(4) + " km/order" },
      { label: "Decision", value: metrics.meanDecisionMs.toFixed(3) + " ms" },
    ];
  }

  function formatDifference(difference) {
    return {
      title: difference.title,
      rows: [
        {
          label: "Late",
          value: signedFixed(difference.latePercentagePoints, 2) + " percentage points",
        },
        {
          label: "Ready to delivery",
          value: signedFixed(difference.meanReadyToDeliveryMin, 2) + " min",
        },
        {
          label: "Distance",
          value: signedFixed(difference.kmPerOrder, 4) + " km/order",
        },
        {
          label: "Decision",
          value: signedFixed(difference.meanDecisionMs, 3) + " ms",
        },
      ],
    };
  }

  function latestReturnMin(model) {
    let end = 0;
    model.strategies.forEach(function (log) {
      log.trips.forEach(function (trip) {
        if (trip.returnMin > end) {
          end = trip.returnMin;
        }
      });
    });
    return end;
  }

  function clampTime(timeMin, endMin) {
    const time = asFinite("time_min", timeMin);
    const end = asFinite("end_min", endMin);
    if (end < 0) {
      throw new Error("end_min must be nonnegative");
    }
    if (time < 0) {
      return 0;
    }
    if (time > end) {
      return end;
    }
    return time;
  }

  function frameAt(model, timeMin, selectedOrderId) {
    const endMin = latestReturnMin(model);
    const time = clampTime(timeMin, endMin);
    const selected = selectedOrderId === undefined ? null : selectedOrderId;
    const complete = time === endMin;
    return {
      timeMin: time,
      endMin: endMin,
      complete: complete,
      metrics: complete ? finalMetrics(model) : null,
      panels: STRATEGIES.map(function (spec) {
        return panelAt(model, spec, time, selected);
      }),
    };
  }

  function playbackState(model, endMin, timeMin, speed, playing, frame, selectedOrderId) {
    return {
      model: model,
      endMin: endMin,
      timeMin: timeMin,
      speed: speed,
      playing: playing,
      frame: frame,
      selectedOrderId: selectedOrderId,
    };
  }

  function hasVisibleOrder(model, timeMin) {
    for (let index = 0; index < STRATEGIES.length; index += 1) {
      const log = model.strategies.get(STRATEGIES[index].id);
      for (let orderIndex = 0; orderIndex < model.orders.length; orderIndex += 1) {
        const order = model.orders[orderIndex];
        if (order.readyMin <= timeMin && timeMin < log.arrival.get(order.id)) {
          return true;
        }
      }
    }
    return false;
  }

  function openingTime(model) {
    const endMin = latestReturnMin(model);
    const candidates = [];
    model.strategies.forEach(function (log) {
      log.trips.forEach(function (trip) {
        const times = [trip.departMin];
        trip.stops.forEach(function (stop) {
          times.push(stop.arrivalMin);
        });
        times.push(trip.returnMin);
        for (let index = 0; index < times.length - 1; index += 1) {
          if (times[index + 1] > times[index]) {
            candidates.push((times[index] + times[index + 1]) / 2);
          }
        }
      });
    });
    candidates.sort(function (left, right) {
      return left - right;
    });
    for (let index = 0; index < candidates.length; index += 1) {
      const time = clampTime(candidates[index], endMin);
      if (hasVisibleOrder(model, time)) {
        return time;
      }
    }
    if (candidates.length > 0) {
      return clampTime(candidates[0], endMin);
    }
    let ready = Infinity;
    model.orders.forEach(function (order) {
      if (order.readyMin < ready) {
        ready = order.readyMin;
      }
    });
    if (Number.isFinite(ready)) {
      return clampTime(ready, endMin);
    }
    return 0;
  }

  function createPlayback(model) {
    const endMin = latestReturnMin(model);
    const timeMin = openingTime(model);
    return playbackState(model, endMin, timeMin, 1, false, frameAt(model, timeMin, null), null);
  }

  function seekState(state, timeMin) {
    const time = clampTime(timeMin, state.endMin);
    const playing = time >= state.endMin ? false : state.playing;
    if (time === state.timeMin && playing === state.playing) {
      return state;
    }
    return playbackState(
      state.model,
      state.endMin,
      time,
      state.speed,
      playing,
      frameAt(state.model, time, state.selectedOrderId),
      state.selectedOrderId,
    );
  }

  function reduce(state, action) {
    if (!action || typeof action.type !== "string") {
      throw new Error("missing action");
    }
    if (action.type === "seek") {
      return seekState(state, action.timeMin);
    }
    if (action.type === "step") {
      return seekState(state, state.timeMin + asFinite("minutes", action.minutes));
    }
    if (action.type === "play") {
      if (state.timeMin >= state.endMin) {
        return playbackState(
          state.model,
          state.endMin,
          0,
          state.speed,
          true,
          frameAt(state.model, 0, state.selectedOrderId),
          state.selectedOrderId,
        );
      }
      if (state.playing) {
        return state;
      }
      return playbackState(
        state.model,
        state.endMin,
        state.timeMin,
        state.speed,
        true,
        state.frame,
        state.selectedOrderId,
      );
    }
    if (action.type === "pause") {
      if (!state.playing) {
        return state;
      }
      return playbackState(
        state.model,
        state.endMin,
        state.timeMin,
        state.speed,
        false,
        state.frame,
        state.selectedOrderId,
      );
    }
    if (action.type === "speed") {
      const speed = asFinite("speed", action.speed);
      if (speed <= 0) {
        throw new Error("speed must be positive");
      }
      return playbackState(
        state.model,
        state.endMin,
        state.timeMin,
        speed,
        state.playing,
        state.frame,
        state.selectedOrderId,
      );
    }
    if (action.type === "tick") {
      if (!state.playing) {
        return state;
      }
      const dt = asFinite("dt_sec", action.dtSec);
      if (dt < 0) {
        throw new Error("dt_sec must be nonnegative");
      }
      if (dt === 0) {
        return state;
      }
      return seekState(state, state.timeMin + dt * state.speed);
    }
    if (action.type === "selectOrder") {
      if (!Object.prototype.hasOwnProperty.call(action, "orderId")) {
        throw new Error("missing order");
      }
      if (action.orderId === null) {
        if (state.selectedOrderId === null) {
          return state;
        }
        return playbackState(
          state.model,
          state.endMin,
          state.timeMin,
          state.speed,
          state.playing,
          frameAt(state.model, state.timeMin, null),
          null,
        );
      }
      const orderId = asInt("order_id", action.orderId);
      if (!state.model.ordersById.has(orderId)) {
        throw new Error("unknown order " + orderId);
      }
      if (state.selectedOrderId === orderId) {
        return state;
      }
      return playbackState(
        state.model,
        state.endMin,
        state.timeMin,
        state.speed,
        state.playing,
        frameAt(state.model, state.timeMin, orderId),
        orderId,
      );
    }
    if (action.type === "replaceCase") {
      if (!action.model) {
        throw new Error("missing model");
      }
      const next = createPlayback(action.model);
      next.speed = state.speed;
      return next;
    }
    throw new Error("unknown action " + action.type);
  }

  function mapView(model, width, height) {
    const pad = 26;
    let minX = model.store.x;
    let maxX = model.store.x;
    let minY = model.store.y;
    let maxY = model.store.y;
    const half = model.areaHalfSideKm;
    if (Number.isFinite(half) && half > 0) {
      minX = Math.min(minX, model.store.x - half);
      maxX = Math.max(maxX, model.store.x + half);
      minY = Math.min(minY, model.store.y - half);
      maxY = Math.max(maxY, model.store.y + half);
    }
    model.orders.forEach(function (order) {
      minX = Math.min(minX, order.x);
      maxX = Math.max(maxX, order.x);
      minY = Math.min(minY, order.y);
      maxY = Math.max(maxY, order.y);
    });
    const spanX = Math.max(maxX - minX, 1e-6);
    const spanY = Math.max(maxY - minY, 1e-6);
    const availW = Math.max(1, width - pad * 2);
    const availH = Math.max(1, height - pad * 2);
    const scale = Math.min(availW / spanX, availH / spanY);
    const worldW = spanX * scale;
    const worldH = spanY * scale;
    const offsetX = (width - worldW) / 2;
    const offsetY = (height - worldH) / 2;
    return {
      scale: scale,
      minX: minX,
      maxX: maxX,
      minY: minY,
      maxY: maxY,
      toX: function (x) {
        return offsetX + (x - minX) * scale;
      },
      toY: function (y) {
        return offsetY + (maxY - y) * scale;
      },
    };
  }

  function sharedMapSize(sizes) {
    let width = Infinity;
    let height = Infinity;
    sizes.forEach(function (size) {
      width = Math.min(width, size.width);
      height = Math.min(height, size.height);
    });
    if (!Number.isFinite(width) || width <= 0) {
      width = 1;
    }
    if (!Number.isFinite(height) || height <= 0) {
      height = 1;
    }
    return { width: width, height: height };
  }

  function canvasPixelSize(cssWidth, cssHeight, devicePixelRatio) {
    const dpr =
      typeof devicePixelRatio === "number" &&
      Number.isFinite(devicePixelRatio) &&
      devicePixelRatio > 0
        ? devicePixelRatio
        : 1;
    const width = Math.max(0, Number(cssWidth) || 0);
    const height = Math.max(0, Number(cssHeight) || 0);
    return {
      width: Math.max(1, Math.round(width * dpr)),
      height: Math.max(1, Math.round(height * dpr)),
    };
  }

  function sliderValue(timeMin, endMin) {
    if (endMin <= 0) {
      return 0;
    }
    return Math.round((clampTime(timeMin, endMin) / endMin) * SLIDER_STEPS);
  }

  function timeFromSlider(value, endMin) {
    return clampTime((Number(value) / SLIDER_STEPS) * endMin, endMin);
  }

  function orderAtCanvasPoint(view, canvasWidth, canvasHeight, orders, x, y, radius) {
    const limit = asFinite("radius", radius);
    if (limit < 0) {
      throw new Error("radius must be nonnegative");
    }
    const width = asFinite("width", canvasWidth);
    const height = asFinite("height", canvasHeight);
    const dx = (width - view.width) / 2;
    const dy = (height - view.height) / 2;
    const px = asFinite("x", x);
    const py = asFinite("y", y);
    let bestId = null;
    let bestDist = limit;
    orders.forEach(function (order) {
      const ox = view.toX(order.x) + dx;
      const oy = view.toY(order.y) + dy;
      const dist = Math.hypot(px - ox, py - oy);
      const nearer = bestId === null || dist < bestDist - 1e-9;
      const tie = Math.abs(dist - bestDist) <= 1e-9 && order.id < bestId;
      if (dist <= bestDist + 1e-9 && (nearer || tie)) {
        bestId = order.id;
        bestDist = dist;
      }
    });
    return bestId;
  }

  function levelLabel(level, intensityPerHour) {
    const raw = String(level).replace(/_/g, " ");
    const name = raw.charAt(0).toUpperCase() + raw.slice(1);
    const rate = Number.isInteger(intensityPerHour)
      ? String(intensityPerHour)
      : String(Math.round(intensityPerHour * 10) / 10);
    return name + " · " + rate + "/h";
  }

  function formatClock(timeMin, endMin) {
    return timeMin.toFixed(1) + " / " + endMin.toFixed(1) + " min";
  }

  return {
    STRATEGIES: STRATEGIES,
    SLIDER_STEPS: SLIDER_STEPS,
    GENERATE_COMMAND: GENERATE_COMMAND,
    SERVE_COMMAND: SERVE_COMMAND,
    RESULTS_NOTE: RESULTS_NOTE,
    DIFFERENCE_TITLE: DIFFERENCE_TITLE,
    dataError: dataError,
    prepareDocument: prepareDocument,
    prepareCase: prepareCase,
    findCase: findCase,
    queueAt: queueAt,
    deliveryCounts: deliveryCounts,
    finalMetrics: finalMetrics,
    formatCounts: formatCounts,
    formatStrategyMetrics: formatStrategyMetrics,
    formatDifference: formatDifference,
    departureMin: departureMin,
    courierPositions: courierPositions,
    latestReturnMin: latestReturnMin,
    openingTime: openingTime,
    frameAt: frameAt,
    orderInspection: orderInspection,
    readyOrderIds: readyOrderIds,
    orderAtCanvasPoint: orderAtCanvasPoint,
    createPlayback: createPlayback,
    reduce: reduce,
    mapView: mapView,
    sharedMapSize: sharedMapSize,
    canvasPixelSize: canvasPixelSize,
    sliderValue: sliderValue,
    timeFromSlider: timeFromSlider,
    levelLabel: levelLabel,
    formatClock: formatClock,
    clampTime: clampTime,
  };
});
