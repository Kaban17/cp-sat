"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const test = require("node:test");

const playback = require("./playback.js");

const repoRoot = path.join(__dirname, "..");
const replayPath = path.join(repoRoot, "results", "experiment", "replay.json");

function loadDocument() {
  assert.ok(
    fs.existsSync(replayPath),
    "results/experiment/replay.json is missing. Generate it before running playback tests.",
  );
  return playback.prepareDocument(JSON.parse(fs.readFileSync(replayPath, "utf8")));
}

test("strategy order and the missing-data command stay fixed", function () {
  assert.deepEqual(
    playback.STRATEGIES.map(function (item) {
      return item.id;
    }),
    ["greedy", "hungarian", "cp_sat_singles", "cp_sat_pairs"],
  );
  const missing = playback.dataError("missing");
  assert.match(missing.summary, /results\/experiment\/replay\.json/);
  assert.match(missing.summary, /web\/index\.html/);
  assert.match(missing.command, /uv run --locked --python 3\.12 python -m courier_batching\.runs --output results\/experiment/);
  assert.match(missing.command, /python3 -m http\.server/);
  assert.match(playback.dataError("schema").summary, /courier-batching-replay-v1/);
  assert.match(playback.dataError("invalid", "Order 4 has no departure.").summary, /Order 4 has no departure/);
  assert.equal(playback.levelLabel("near_capacity", 40), "Near capacity · 40/h");
});

test("the page does not load a network, audio, or a build step", function () {
  for (const name of ["index.html", "app.js", "playback.js", "styles.css"]) {
    const text = fs.readFileSync(path.join(__dirname, name), "utf8");
    assert.doesNotMatch(text, /https?:\/\//);
    assert.doesNotMatch(text, /<audio\b|new Audio\(/);
    assert.doesNotMatch(text, /cdn\.|unpkg|jsdelivr/i);
  }
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.match(html, /playback\.js/);
  assert.match(html, /id="play"/);
  assert.match(html, /id="seek"/);
  assert.match(html, /id="load"/);
  assert.match(html, /id="seed"/);
});

test("map scale is shared, isotropic, and canvas pixels follow the display density", function () {
  const document = loadDocument();
  const model = document.cases[0];
  const size = playback.sharedMapSize([
    { width: 200, height: 180 },
    { width: 240, height: 190 },
  ]);
  assert.deepEqual(size, { width: 200, height: 180 });
  const view = playback.mapView(model, size.width, size.height);
  const again = playback.mapView(model, size.width, size.height);
  assert.equal(view.scale, again.scale);
  assert.ok(Math.abs(view.toX(1) - view.toX(0) - view.scale) < 1e-9);
  assert.ok(Math.abs(view.toY(0) - view.toY(1) - view.scale) < 1e-9);
  assert.deepEqual(playback.canvasPixelSize(100, 50, 2), { width: 200, height: 100 });
  assert.deepEqual(playback.canvasPixelSize(10.2, 10.4, 1.5), {
    width: Math.round(10.2 * 1.5),
    height: Math.round(10.4 * 1.5),
  });
  assert.deepEqual(playback.canvasPixelSize(0, 0, 0), { width: 1, height: 1 });
});

test("opening frame is paused and populated, and seeking does not keep stale state", function () {
  const document = loadDocument();
  for (const model of document.cases) {
    const opened = playback.createPlayback(model);
    assert.equal(opened.playing, false);
    assert.equal(opened.timeMin, playback.openingTime(model));
    assert.ok(opened.timeMin >= 0 && opened.timeMin <= opened.endMin);
    assert.equal(opened.endMin, playback.latestReturnMin(model));
    assert.ok(opened.frame.panels.some(function (panel) {
      return panel.orders.length > 0;
    }));
    assert.ok(opened.frame.panels.some(function (panel) {
      return panel.routes.length > 0;
    }));
    assert.equal(opened.frame.timeMin, opened.timeMin);
    assert.deepEqual(
      opened.frame.panels.map(function (panel) {
        return panel.id;
      }),
      playback.STRATEGIES.map(function (item) {
        return item.id;
      }),
    );
    for (const panel of opened.frame.panels) {
      assert.deepEqual(panel.queue, playback.queueAt(model, panel.id, opened.frame.timeMin));
      const waiting = panel.orders
        .filter(function (order) {
          return order.state === "waiting";
        })
        .map(function (order) {
          return order.id;
        })
        .sort(function (left, right) {
          return left - right;
        });
      const queued = panel.queue.slice().sort(function (left, right) {
        return left - right;
      });
      assert.deepEqual(waiting, queued);
    }

    const times = [0, opened.timeMin, opened.endMin / 2, opened.endMin, 12.25];
    for (const time of times) {
      const direct = playback.frameAt(model, time);
      const via = playback.reduce(
        playback.reduce(opened, { type: "seek", timeMin: opened.endMin }),
        { type: "seek", timeMin: time },
      );
      assert.equal(via.frame.timeMin, direct.timeMin);
      assert.equal(opened.timeMin, playback.openingTime(model));
      assert.deepEqual(
        via.frame.panels.map(function (panel) {
          return panel.queue;
        }),
        direct.panels.map(function (panel) {
          return panel.queue;
        }),
      );
      assert.deepEqual(
        via.frame.panels.map(function (panel) {
          return panel.couriers;
        }),
        direct.panels.map(function (panel) {
          return panel.couriers;
        }),
      );
      assert.deepEqual(
        via.frame.panels.map(function (panel) {
          return panel.orders;
        }),
        direct.panels.map(function (panel) {
          return panel.orders;
        }),
      );
      assert.ok(direct.panels.every(function (panel) {
        return true;
      }));
      for (const panel of via.frame.panels) {
        assert.deepEqual(panel.queue, playback.queueAt(model, panel.id, via.frame.timeMin));
        const positions = playback.courierPositions(model, panel.id, via.frame.timeMin);
        for (const courier of panel.couriers) {
          const point = positions.get(courier.id);
          assert.equal(courier.x, point.x);
          assert.equal(courier.y, point.y);
        }
      }
    }
  }
});

test("steps, speed, and the end of the recording stay on one clock", function () {
  const model = loadDocument().cases[0];
  let state = playback.createPlayback(model);
  state = playback.reduce(state, { type: "seek", timeMin: 10.2 });
  state = playback.reduce(state, { type: "step", minutes: 1 });
  assert.equal(state.timeMin, 11.2);
  state = playback.reduce(state, { type: "step", minutes: -1 });
  assert.equal(state.timeMin, 10.2);
  state = playback.reduce(state, { type: "step", minutes: -1000 });
  assert.equal(state.timeMin, 0);
  assert.equal(state.playing, false);

  state = playback.reduce(state, { type: "seek", timeMin: 10 });
  state = playback.reduce(state, { type: "play" });
  state = playback.reduce(state, { type: "speed", speed: 2 });
  const before = state;
  state = playback.reduce(state, { type: "tick", dtSec: 0.5 });
  assert.equal(before.timeMin, 10);
  assert.equal(state.timeMin, 11);
  assert.equal(state.playing, true);
  assert.equal(state.frame.timeMin, 11);
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.queue.join(",") === playback.queueAt(model, panel.id, 11).join(",");
  }));

  state = playback.reduce(state, { type: "seek", timeMin: state.endMin - 0.25 });
  state = playback.reduce(state, { type: "play" });
  state = playback.reduce(state, { type: "speed", speed: 1 });
  state = playback.reduce(state, { type: "tick", dtSec: 1 });
  assert.equal(state.timeMin, state.endMin);
  assert.equal(state.playing, false);
  state = playback.reduce(state, { type: "play" });
  assert.equal(state.playing, true);
  assert.equal(state.timeMin, 0);

  const other = loadDocument().cases[1];
  const replaced = playback.reduce(state, { type: "replaceCase", model: other });
  assert.equal(replaced.playing, false);
  assert.equal(replaced.model, other);
  assert.equal(replaced.speed, state.speed);
  assert.equal(replaced.timeMin, playback.openingTime(other));
  assert.deepEqual(replaced.frame, playback.frameAt(other, replaced.timeMin));
  assert.equal(state.model, model);
});

test("orders appear at readiness and leave the queue at departure", function () {
  const document = loadDocument();
  for (const model of document.cases) {
    const earliest = model.orders.reduce(function (best, order) {
      return order.readyMin < best.readyMin ? order : best;
    });
    for (const spec of playback.STRATEGIES) {
      const before = playback.queueAt(model, spec.id, earliest.readyMin - 1e-7);
      assert.equal(before.includes(earliest.id), false);
      const hidden = playback.frameAt(model, earliest.readyMin - 1e-7);
      const hiddenPanel = hidden.panels.find(function (item) {
        return item.id === spec.id;
      });
      if (hidden.timeMin < earliest.readyMin) {
        assert.equal(
          hiddenPanel.orders.some(function (order) {
            return order.id === earliest.id;
          }),
          false,
        );
      }
      const depart = playback.departureMin(model, spec.id, earliest.id);
      if (earliest.readyMin < depart) {
        assert.equal(playback.queueAt(model, spec.id, earliest.readyMin).includes(earliest.id), true);
        const shown = playback.frameAt(model, earliest.readyMin);
        const panel = shown.panels.find(function (item) {
          return item.id === spec.id;
        });
        const order = panel.orders.find(function (item) {
          return item.id === earliest.id;
        });
        assert.equal(order.state, "waiting");
        assert.equal(playback.queueAt(model, spec.id, depart).includes(earliest.id), false);
        const left = playback.frameAt(model, depart);
        const after = left.panels.find(function (item) {
          return item.id === spec.id;
        });
        const still = after.orders.find(function (item) {
          return item.id === earliest.id;
        });
        if (still) {
          assert.equal(still.state, "enroute");
        }
      }
    }
  }
});

test("playback matches the Python replay geometry", { timeout: 120000 }, function () {
  const script = [
    "import json, math, sys",
    "from pathlib import Path",
    "from courier_batching import (",
    "    CONFIGURATION_NAMES, Assignment, Order, build_replay_case, courier_positions,",
    "    make_scenario, queue_at, replay_document, select_case, simulate,",
    ")",
    "",
    "def loaded(scenario, results, level, seed):",
    "    if not isinstance(results, dict):",
    "        results = {name: results for name in CONFIGURATION_NAMES}",
    "    case = build_replay_case(",
    "        level=level,",
    "        seed=seed,",
    "        intensity_per_hour=1.0,",
    "        horizon_min=1.0,",
    "        area_half_side_km=1.0,",
    "        deadline_slack_min=1.0,",
    "        deadline_slack_max_min=None,",
    "        scenario=scenario,",
    "        results=results,",
    "    )",
    "    document = json.loads(json.dumps(replay_document([case])))",
    "    return select_case(document, level=level, seed=seed)",
    "",
    "def rows_for(case, times):",
    "    rows = []",
    "    for name in CONFIGURATION_NAMES:",
    "        for time in times:",
    "            positions = courier_positions(case, name, time)",
    "            rows.append({",
    "                'strategy': name,",
    "                'time': time,",
    "                'queue': list(queue_at(case, name, time)),",
    "                'positions': {str(key): [value[0], value[1]] for key, value in sorted(positions.items())},",
    "            })",
    "    return rows",
    "",
    "def boundaries(view):",
    "    if view.time_min == 0.0:",
    "        return (",
    "            Assignment(courier_id=2, order_ids=(8,)),",
    "            Assignment(courier_id=1, order_ids=(2,)),",
    "        )",
    "    return (Assignment(courier_id=2, order_ids=(9,)),)",
    "",
    "boundary = make_scenario(",
    "    darkstore_x_km=1.0,",
    "    darkstore_y_km=1.0,",
    "    orders=(",
    "        Order(order_id=8, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),",
    "        Order(order_id=2, x_km=4.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),",
    "        Order(order_id=9, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),",
    "    ),",
    "    courier_count=2,",
    "    speed_km_per_min=1.0,",
    ")",
    "",
    "def wait_then_pair(view):",
    "    if view.time_min == 0.0:",
    "        return ()",
    "    return (Assignment(courier_id=1, order_ids=(1, 2)),)",
    "",
    "paired = make_scenario(",
    "    darkstore_x_km=0.0,",
    "    darkstore_y_km=0.0,",
    "    orders=(",
    "        Order(order_id=2, x_km=0.0, y_km=4.0, ready_min=0.0, deadline_min=40.0),",
    "        Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=40.0),",
    "    ),",
    "    courier_count=2,",
    "    speed_km_per_min=0.5,",
    ")",
    "",
    "def both_same_point(view):",
    "    return (Assignment(courier_id=1, order_ids=(1, 2)),)",
    "",
    "same_point = make_scenario(",
    "    darkstore_x_km=0.0,",
    "    darkstore_y_km=0.0,",
    "    orders=(",
    "        Order(order_id=1, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),",
    "        Order(order_id=2, x_km=3.0, y_km=0.0, ready_min=0.0, deadline_min=20.0),",
    "    ),",
    "    courier_count=1,",
    "    speed_km_per_min=1.0,",
    ")",
    "",
    "def one_stop(view):",
    "    return (Assignment(courier_id=1, order_ids=(1,)),)",
    "",
    "diagonal = make_scenario(",
    "    darkstore_x_km=0.0,",
    "    darkstore_y_km=0.0,",
    "    orders=(Order(order_id=1, x_km=1.0, y_km=1.0, ready_min=0.0, deadline_min=5.0),),",
    "    courier_count=1,",
    "    speed_km_per_min=1.0,",
    ")",
    "diagonal_case = loaded(diagonal, simulate(diagonal, one_stop), 'diagonal', 4)",
    "arrival = diagonal_case['strategies']['greedy']['trips'][0]['stops'][0]['arrival_min']",
    "",
    "def late_dispatch(view):",
    "    return (Assignment(courier_id=1, order_ids=(4,)),)",
    "",
    "late = make_scenario(",
    "    darkstore_x_km=0.0,",
    "    darkstore_y_km=0.0,",
    "    orders=(Order(order_id=4, x_km=2.0, y_km=0.0, ready_min=2.5, deadline_min=20.0),),",
    "    courier_count=1,",
    "    speed_km_per_min=1.0,",
    ")",
    "",
    "def immediate(view):",
    "    if not view.ready_orders or not view.available_courier_ids:",
    "        return ()",
    "    order = view.ready_orders[0]",
    "    return (Assignment(courier_id=view.available_courier_ids[0], order_ids=(order.order_id,)),)",
    "",
    "def delayed(view):",
    "    if view.time_min < 5:",
    "        return ()",
    "    return immediate(view)",
    "",
    "split = make_scenario(",
    "    darkstore_x_km=0.0,",
    "    darkstore_y_km=0.0,",
    "    orders=(",
    "        Order(order_id=1, x_km=2.0, y_km=0.0, ready_min=0.0, deadline_min=30.0),",
    "        Order(order_id=2, x_km=0.0, y_km=2.0, ready_min=0.0, deadline_min=30.0),",
    "    ),",
    "    courier_count=2,",
    "    speed_km_per_min=1.0,",
    ")",
    "now = simulate(split, immediate)",
    "later = simulate(split, delayed)",
    "",
    "synthetic = [",
    "    {'name': 'boundaries', 'case': loaded(boundary, simulate(boundary, boundaries), 'edge', 1), 'times': [-0.1, 0, 0.5, 1, 3, 4.5, 6, 6.5]},",
    "    {'name': 'pair', 'case': loaded(paired, simulate(paired, wait_then_pair), 'triangle', 2), 'times': [0, 1, 4, 7, 12, 17, 21, 25]},",
    "    {'name': 'same-point', 'case': loaded(same_point, simulate(same_point, both_same_point), 'same', 3), 'times': [0, 1.5, 3, 4.5, 6]},",
    "    {'name': 'diagonal', 'case': diagonal_case, 'times': [0, arrival / 3, arrival / 2, arrival]},",
    "    {'name': 'late', 'case': loaded(late, simulate(late, late_dispatch), 'late', 5), 'times': [math.nextafter(2.5, 0.0), 2.5, 3, 4, 5, 6, 7]},",
    "    {'name': 'split', 'case': loaded(split, {'greedy': now, 'hungarian': now, 'cp_sat_singles': later, 'cp_sat_pairs': later}, 'split', 6), 'times': [0, 1, 4.5, 5, 6]},",
    "]",
    "packed = []",
    "for item in synthetic:",
    "    packed.append({'name': item['name'], 'case': item['case'], 'rows': rows_for(item['case'], item['times'])})",
    "",
    "document = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))",
    "real = []",
    "for case in document['cases']:",
    "    ready = min(order['ready_min'] for order in case['orders'])",
    "    depart = case['strategies']['greedy']['trips'][0]['depart_min']",
    "    arrival_min = case['strategies']['greedy']['trips'][0]['stops'][0]['arrival_min']",
    "    end = max(trip['return_min'] for name in CONFIGURATION_NAMES for trip in case['strategies'][name]['trips'])",
    "    times = [0, ready, math.nextafter(ready, -1.0) if ready > 0 else -0.1, depart, arrival_min, (depart + arrival_min) / 2, end, 12.25]",
    "    real.append({'level': case['level'], 'seed': case['seed'], 'rows': rows_for(case, times)})",
    "json.dump({'synthetic': packed, 'real': real}, sys.stdout)",
  ].join("\n");

  const result = spawnSync(
    "uv",
    ["run", "--locked", "--python", "3.12", "python", "-", replayPath],
    { cwd: repoRoot, input: script, encoding: "utf8" },
  );
  assert.equal(result.status, 0, result.stderr || result.stdout);
  const oracle = JSON.parse(result.stdout);

  function compare(model, rows) {
    for (const row of rows) {
      assert.deepEqual(playback.queueAt(model, row.strategy, row.time), row.queue);
      const positions = playback.courierPositions(model, row.strategy, row.time);
      for (const [id, point] of Object.entries(row.positions)) {
        const got = positions.get(Number(id));
        assert.ok(Math.abs(got.x - point[0]) < 1e-9, row.strategy + " x at " + row.time);
        assert.ok(Math.abs(got.y - point[1]) < 1e-9, row.strategy + " y at " + row.time);
      }
      const frame = playback.frameAt(model, row.time);
      assert.equal(frame.panels.length, 4);
      assert.ok(frame.panels.every(function (panel) {
        return panel.queue.join(",") === playback.queueAt(model, panel.id, frame.timeMin).join(",");
      }));
      const panel = frame.panels.find(function (item) {
        return item.id === row.strategy;
      });
      const waiting = panel.orders
        .filter(function (order) {
          return order.state === "waiting";
        })
        .map(function (order) {
          return order.id;
        })
        .sort(function (left, right) {
          return left - right;
        });
      const displayedQueue = playback.queueAt(model, row.strategy, frame.timeMin);
      assert.deepEqual(
        waiting,
        displayedQueue.slice().sort(function (left, right) {
          return left - right;
        }),
      );
      if (row.time === frame.timeMin) {
        assert.deepEqual(waiting, row.queue.slice().sort(function (left, right) {
          return left - right;
        }));
      }
    }
  }

  for (const item of oracle.synthetic) {
    const document = playback.prepareDocument({
      schema: "courier-batching-replay-v1",
      cases: [item.case],
    });
    compare(document.cases[0], item.rows);
    if (item.name === "split") {
      const atOne = item.rows.filter(function (row) {
        return row.time === 1;
      });
      const greedy = atOne.find(function (row) {
        return row.strategy === "greedy";
      });
      const pairs = atOne.find(function (row) {
        return row.strategy === "cp_sat_pairs";
      });
      assert.notDeepEqual(greedy.queue, pairs.queue);
      const frame = playback.frameAt(document.cases[0], 1);
      assert.deepEqual(frame.panels[0].queue, greedy.queue);
      assert.deepEqual(frame.panels[3].queue, pairs.queue);
      assert.equal(frame.timeMin, 1);
    }
  }

  const experiment = loadDocument();
  for (const item of oracle.real) {
    compare(playback.findCase(experiment, item.level, item.seed), item.rows);
  }
});

function decisionModel() {
  function trip(courierId, departMin, stops, returnMin) {
    return {
      courier_id: courierId,
      depart_min: departMin,
      return_min: returnMin,
      stops: stops.map(function (stop) {
        return { order_id: stop[0], arrival_min: stop[1] };
      }),
    };
  }
  const queued = {
    trips: [
      trip(1, 2, [[2, 5]], 8),
      trip(2, 2, [[3, 5.2]], 8.4),
      trip(1, 8, [[1, 12]], 16),
    ],
  };
  const paired = {
    trips: [
      trip(1, 2, [[2, 5], [3, 5.2]], 8.4),
      trip(2, 2, [[1, 6]], 10),
    ],
  };
  return playback.prepareCase({
    level: "decision",
    seed: 1,
    intensity_per_hour: 3,
    horizon_min: 30,
    area_half_side_km: 4,
    speed_km_per_min: 1,
    darkstore_x_km: 0,
    darkstore_y_km: 0,
    courier_ids: [1, 2],
    orders: [
      { order_id: 1, x_km: 0, y_km: 4, ready_min: 2, deadline_min: 4 },
      { order_id: 2, x_km: 3, y_km: 0, ready_min: 2, deadline_min: 30 },
      { order_id: 3, x_km: 3.2, y_km: 0, ready_min: 2, deadline_min: 40 },
    ],
    strategies: {
      greedy: queued,
      hungarian: queued,
      cp_sat_singles: queued,
      cp_sat_pairs: paired,
    },
  });
}

test("one strategy pairs nearby orders while another queues one", function () {
  const model = decisionModel();
  assert.equal(model.orders.length, 3);
  assert.deepEqual(model.courierIds, [1, 2]);
  const near = model.ordersById.get(2);
  const neighbor = model.ordersById.get(3);
  const far = model.ordersById.get(1);
  const span = function (left, right) {
    return Math.hypot(left.x - right.x, left.y - right.y);
  };
  assert.ok(span(near, neighbor) < span(far, near));
  assert.ok(span(near, neighbor) < span(far, neighbor));

  const atThree = playback.frameAt(model, 3);
  const greedy = atThree.panels[0];
  const hungarian = atThree.panels[1];
  const singles = atThree.panels[2];
  const pairs = atThree.panels[3];
  assert.deepEqual(greedy.queue, [1]);
  assert.deepEqual(hungarian.queue, [1]);
  assert.deepEqual(singles.queue, [1]);
  assert.ok(singles.routes.every(route => route.stops.length === 1));
  assert.deepEqual(pairs.queue, []);
  assert.ok(greedy.routes.every(function (route) {
    return route.stops.length === 1 && route.stops[0].sequence === 1;
  }));
  assert.equal(greedy.routes.some(function (route) {
    return route.stops[0].orderId === 1;
  }), false);
  const pairedRoute = pairs.routes.find(function (route) {
    return route.stops.length === 2;
  });
  assert.deepEqual(pairedRoute.stops.map(function (stop) {
    return stop.orderId;
  }), [2, 3]);
  assert.deepEqual(pairedRoute.stops.map(function (stop) {
    return stop.sequence;
  }), [1, 2]);
  assert.deepEqual(pairedRoute.points.slice(1, 3).map(function (point) {
    return [point.x, point.y];
  }), [[3, 0], [3.2, 0]]);

  const waiting = greedy.orders.find(function (order) {
    return order.id === 1;
  });
  assert.equal(waiting.state, "waiting");
  assert.equal(waiting.overdue, false);
  const atFive = playback.frameAt(model, 5);
  const overdue = atFive.panels[0].orders.find(function (order) {
    return order.id === 1;
  });
  assert.equal(overdue.state, "waiting");
  assert.equal(overdue.overdue, true);
  const enroute = atFive.panels[3].orders.find(function (order) {
    return order.id === 1;
  });
  assert.equal(enroute.state, "enroute");
  assert.equal(enroute.overdue, true);
  assert.equal(enroute.stopIndex, 1);
  assert.equal(enroute.courierId, 2);
});

test("selecting an order stays aligned across maps and hides the future", function () {
  const model = decisionModel();
  let state = playback.reduce(playback.createPlayback(model), { type: "seek", timeMin: 0 });
  state = playback.reduce(state, { type: "selectOrder", orderId: 1 });
  assert.equal(state.selectedOrderId, 1);
  assert.equal(playback.reduce(state, { type: "selectOrder", orderId: 1 }), state);
  assert.deepEqual(playback.readyOrderIds(model, 0), []);
  const early = playback.orderInspection(model, 1, 0);
  assert.deepEqual(early, { id: 1, ready: false });
  assert.equal("x" in early, false);
  assert.equal("deadlineMin" in early, false);
  assert.equal("strategies" in early, false);
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.selection === null && panel.orders.length === 0;
  }));

  state = playback.reduce(state, { type: "seek", timeMin: 5 });
  const during = playback.orderInspection(model, 1, state.timeMin);
  assert.equal(during.deadlineMin, 4);
  const greedyNow = during.strategies[0];
  const pairsNow = during.strategies[3];
  assert.equal(greedyNow.status, "Waiting, overdue");
  assert.equal(greedyNow.deliveryMin, null);
  assert.equal(greedyNow.waitingMin, 3);
  assert.equal(pairsNow.status, "Courier 2, stop 1 of 1, overdue");
  assert.equal(pairsNow.deliveryMin, null);
  assert.equal(pairsNow.stopIndex, 1);
  assert.equal(pairsNow.stopCount, 1);
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.selection.id === 1 && panel.selection.x === 0 && panel.selection.y === 4;
  }));

  state = playback.reduce(state, { type: "seek", timeMin: 6 });
  const delivered = playback.orderInspection(model, 1, 6).strategies[3];
  const stillWaiting = playback.orderInspection(model, 1, 6).strategies[0];
  assert.equal(delivered.status, "Delivered late");
  assert.equal(delivered.deliveryMin, 6);
  assert.equal(delivered.waitingMin, 0);
  assert.equal(pairsNow.waitingMin, 0);
  assert.equal(stillWaiting.deliveryMin, null);
  assert.equal(stillWaiting.status, "Waiting, overdue");
  const pairsPanel = state.frame.panels[3];
  const greedyPanel = state.frame.panels[0];
  assert.equal(pairsPanel.selection.delivered, true);
  assert.equal(pairsPanel.orders.some(function (order) {
    return order.id === 1;
  }), false);
  assert.equal(greedyPanel.selection.delivered, false);
  assert.equal(greedyPanel.selection.x, pairsPanel.selection.x);
  assert.equal(greedyPanel.selection.y, pairsPanel.selection.y);
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.selection.id === 1;
  }));

  state = playback.reduce(state, { type: "seek", timeMin: 0 });
  assert.equal(state.selectedOrderId, 1);
  assert.deepEqual(playback.orderInspection(model, 1, state.timeMin), { id: 1, ready: false });
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.selection === null;
  }));

  state = playback.reduce(state, { type: "selectOrder", orderId: null });
  assert.equal(state.selectedOrderId, null);
  assert.ok(state.frame.panels.every(function (panel) {
    return panel.selection === null;
  }));
  assert.throws(
    function () {
      playback.reduce(state, { type: "selectOrder", orderId: 99 });
    },
    /unknown order/,
  );

  const other = playback.prepareCase({
    level: "other",
    seed: 2,
    intensity_per_hour: 1,
    horizon_min: 10,
    area_half_side_km: 1,
    speed_km_per_min: 1,
    darkstore_x_km: 0,
    darkstore_y_km: 0,
    courier_ids: [1],
    orders: [
      { order_id: 7, x_km: 1, y_km: 0, ready_min: 0, deadline_min: 5 },
    ],
    strategies: {
      greedy: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 7, arrival_min: 1 }] }] },
      hungarian: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 7, arrival_min: 1 }] }] },
      cp_sat_singles: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 7, arrival_min: 1 }] }] },
      cp_sat_pairs: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 7, arrival_min: 1 }] }] },
    },
  });
  state = playback.reduce(state, { type: "selectOrder", orderId: 1 });
  const replaced = playback.reduce(state, { type: "replaceCase", model: other });
  assert.equal(replaced.selectedOrderId, null);
  assert.equal(replaced.model, other);
  assert.ok(replaced.frame.panels.every(function (panel) {
    return panel.selection === null;
  }));
  assert.equal(state.selectedOrderId, 1);

  const view = playback.mapView(model, 220, 180);
  view.width = 220;
  view.height = 180;
  const targets = [
    { id: 3, x: 3.2, y: 0 },
    { id: 2, x: 3, y: 0 },
  ];
  assert.equal(
    playback.orderAtCanvasPoint(view, 220, 180, targets, view.toX(3), view.toY(0), 12),
    2,
  );
  assert.equal(playback.orderAtCanvasPoint(view, 220, 180, targets, -40, -40, 8), null);
  const shared = targets[0];
  assert.equal(
    playback.orderAtCanvasPoint(
      view,
      240,
      200,
      targets,
      view.toX(shared.x) + (240 - 220) / 2,
      view.toY(shared.y) + (200 - 180) / 2,
      12,
    ),
    3,
  );
});

test("the order control is available in the page", function () {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const app = fs.readFileSync(path.join(__dirname, "app.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "styles.css"), "utf8");
  assert.match(html, /id="order"/);
  assert.match(html, /id="order-summary"/);
  assert.match(html, /id="order-compare"/);
  assert.match(html, /id="results"/);
  assert.match(html, /id="metric-cards"/);
  assert.match(html, /id="metric-diff"/);
  assert.match(app, /selectOrder/);
  assert.match(app, /orderAtCanvasPoint/);
  assert.match(app, /deliveryMin === null/);
  assert.match(app, /renderCounts/);
  assert.match(app, /frame\.metrics/);
  assert.match(app, /replaceChildren\(\)/);
  assert.match(css, /\.order-compare/);
  assert.match(css, /\.map-counts/);
  assert.match(css, /\.metric-cards/);
  assert.match(css, /max-width: 520px/);
  assert.match(css, /max-width: 720px/);
});

function closeEnough(actual, expected, label) {
  const scale = Math.max(1, Math.abs(expected));
  assert.ok(
    Math.abs(actual - expected) <= 1e-8 * scale,
    label + ": " + actual + " vs " + expected,
  );
}

function metricsCase() {
  const model = decisionModel();
  const rawDecisions = {
    greedy: [],
    hungarian: [],
    cp_sat_singles: [{ time_min: 2, computation_sec: 0.002, wait: false }],
    cp_sat_pairs: [
      { time_min: 2, computation_sec: 0.004, wait: false },
      { time_min: 3, computation_sec: 0.008, wait: true },
    ],
  };
  playback.STRATEGIES.forEach(function (spec) {
    model.strategies.get(spec.id).decisions = rawDecisions[spec.id].map(function (decision) {
      return {
        timeMin: decision.time_min,
        computationSec: decision.computation_sec,
        wait: decision.wait,
      };
    });
  });
  return model;
}

test("late counts follow deliveries and seeking does not keep them", function () {
  const model = decisionModel();
  const pairsAt = function (time) {
    return playback.deliveryCounts(model, "cp_sat_pairs", time);
  };
  const greedyAt = function (time) {
    return playback.deliveryCounts(model, "greedy", time);
  };
  assert.deepEqual(pairsAt(4.9), { queue: 0, delivered: 0, late: 0 });
  assert.deepEqual(greedyAt(5), { queue: 1, delivered: 1, late: 0 });
  assert.equal(greedyAt(5).queue, playback.queueAt(model, "greedy", 5).length);
  const overdue = playback.frameAt(model, 5).panels[0];
  assert.equal(overdue.orders.some(function (order) {
    return order.id === 1 && order.overdue;
  }), true);
  assert.deepEqual(overdue.counts, { queue: 1, delivered: 1, late: 0 });
  assert.deepEqual(pairsAt(5), { queue: 0, delivered: 1, late: 0 });
  assert.deepEqual(pairsAt(6), { queue: 0, delivered: 3, late: 1 });
  assert.deepEqual(greedyAt(6), { queue: 1, delivered: 2, late: 0 });

  let state = playback.reduce(playback.createPlayback(model), { type: "seek", timeMin: 6 });
  assert.equal(state.frame.panels[3].counts.late, 1);
  state = playback.reduce(state, { type: "seek", timeMin: 4.9 });
  assert.deepEqual(state.frame.panels[3].counts, pairsAt(4.9));
  assert.equal(state.frame.metrics, null);
  assert.equal(state.frame.complete, false);
  state = playback.reduce(state, { type: "step", minutes: 1.1 });
  assert.deepEqual(state.frame.panels[3].counts, pairsAt(6));

  const ended = playback.reduce(state, { type: "seek", timeMin: state.endMin });
  assert.equal(ended.frame.complete, true);
  assert.equal(ended.frame.metrics.strategies.length, 4);
  const restarted = playback.reduce(ended, { type: "play" });
  assert.equal(restarted.timeMin, 0);
  assert.equal(restarted.frame.metrics, null);
  assert.deepEqual(restarted.frame.panels[3].counts, pairsAt(0));
  assert.equal(ended.frame.panels[3].counts.late, 1);

  const other = playback.prepareCase({
    level: "deadline",
    seed: 1,
    intensity_per_hour: 1,
    horizon_min: 10,
    area_half_side_km: 1,
    speed_km_per_min: 1,
    darkstore_x_km: 0,
    darkstore_y_km: 0,
    courier_ids: [1],
    orders: [{ order_id: 4, x_km: 1, y_km: 0, ready_min: 0, deadline_min: 4 }],
    strategies: {
      greedy: { trips: [{ courier_id: 1, depart_min: 0, return_min: 8, stops: [{ order_id: 4, arrival_min: 4 }] }] },
      hungarian: { trips: [{ courier_id: 1, depart_min: 0, return_min: 8, stops: [{ order_id: 4, arrival_min: 4 }] }] },
      cp_sat_singles: { trips: [{ courier_id: 1, depart_min: 0, return_min: 8, stops: [{ order_id: 4, arrival_min: 4 }] }] },
      cp_sat_pairs: { trips: [{ courier_id: 1, depart_min: 0, return_min: 8, stops: [{ order_id: 4, arrival_min: 4 }] }] },
    },
  });
  assert.deepEqual(playback.deliveryCounts(other, "greedy", 4), { queue: 0, delivered: 1, late: 0 });
  const switched = playback.reduce(ended, { type: "replaceCase", model: other });
  assert.equal(switched.model, other);
  assert.equal(switched.frame.metrics, null);
  assert.equal(switched.frame.panels[0].counts.delivered, playback.frameAt(other, switched.timeMin).panels[0].counts.delivered);
  assert.notEqual(switched.frame.panels[0].counts.delivered, ended.frame.panels[0].counts.delivered);
});

test("final metrics include returns and wait decisions", function () {
  const model = metricsCase();
  const metrics = playback.finalMetrics(model);
  const pairs = metrics.strategies[3];
  const singles = metrics.strategies[2];
  assert.equal(pairs.id, "cp_sat_pairs");
  closeEnough(pairs.kmPerOrder, 4.8, "pairs km");
  closeEnough(pairs.meanReadyToDeliveryMin, 3.4, "pairs ready");
  closeEnough(pairs.latePercent, 100 / 3, "pairs late");
  closeEnough(pairs.meanDecisionMs, 6, "pairs decision");
  closeEnough(singles.kmPerOrder, 6.8, "singles km");
  closeEnough(singles.meanReadyToDeliveryMin, 5.4, "singles ready");
  closeEnough(singles.meanDecisionMs, 2, "singles decision");
  closeEnough(metrics.difference.latePercentagePoints, 0, "late pp");
  closeEnough(metrics.difference.meanReadyToDeliveryMin, -2, "ready diff");
  closeEnough(metrics.difference.kmPerOrder, -2, "km diff");
  closeEnough(metrics.difference.meanDecisionMs, 4, "decision diff");
  assert.equal(metrics.difference.title, "CP-SAT pairs − singles");
  const shown = playback.formatDifference(metrics.difference);
  assert.deepEqual(shown.rows.map(function (row) {
    return row.value;
  }), [
    "0.00 percentage points",
    "−2.00 min",
    "−2.0000 km/order",
    "+4.000 ms",
  ]);
  assert.deepEqual(playback.formatStrategyMetrics(pairs).map(function (row) {
    return row.value;
  }), ["33.33%", "3.40 min", "4.8000 km/order", "6.000 ms"]);
  assert.equal(playback.formatCounts({ queue: 2, delivered: 3, late: 1 }), "Queue 2 · Delivered 3 · Late 1");

  const end = playback.frameAt(model, playback.latestReturnMin(model));
  assert.equal(end.complete, true);
  assert.equal(end.metrics.strategies[3].meanDecisionMs, pairs.meanDecisionMs);
  const beforeEnd = playback.frameAt(model, end.endMin - 0.01);
  assert.equal(beforeEnd.metrics, null);
  assert.throws(
    function () {
      playback.prepareCase({
        level: "bad-decision",
        seed: 1,
        intensity_per_hour: 1,
        horizon_min: 5,
        area_half_side_km: 1,
        speed_km_per_min: 1,
        darkstore_x_km: 0,
        darkstore_y_km: 0,
        courier_ids: [1],
        orders: [{ order_id: 1, x_km: 1, y_km: 0, ready_min: 0, deadline_min: 5 }],
        strategies: {
          greedy: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 1, arrival_min: 1 }] }], decisions: [{ time_min: 0, computation_sec: 0.1 }] },
          hungarian: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 1, arrival_min: 1 }] }] },
          cp_sat_singles: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 1, arrival_min: 1 }] }] },
          cp_sat_pairs: { trips: [{ courier_id: 1, depart_min: 0, return_min: 2, stops: [{ order_id: 1, arrival_min: 1 }] }] },
        },
      });
    },
    /wait flag/,
  );
});

test("replay metrics match main.json on the same stream", function () {
  const mainPath = path.join(repoRoot, "results", "experiment", "main.json");
  assert.ok(fs.existsSync(mainPath), "results/experiment/main.json is missing");
  const main = JSON.parse(fs.readFileSync(mainPath, "utf8"));
  const replay = JSON.parse(fs.readFileSync(replayPath, "utf8"));
  const document = playback.prepareDocument(replay);
  assert.equal(document.cases.length, main.runs.length / 4);
  let sawWait = false;
  document.cases.forEach(function (model) {
    const metrics = playback.finalMetrics(model);
    const rawCase = replay.cases.find(function (item) {
      return item.level === model.level && item.seed === model.seed;
    });
    metrics.strategies.forEach(function (row) {
      const run = main.runs.find(function (item) {
        return item.level === model.level && item.seed === model.seed && item.configuration === row.id;
      });
      assert.ok(run, model.level + " seed " + model.seed + " " + row.id);
      closeEnough(row.latePercent, 100 * run.late_fraction, "late");
      closeEnough(row.meanReadyToDeliveryMin, run.mean_ready_to_delivery_min, "ready");
      closeEnough(row.kmPerOrder, run.km_per_delivered_order, "km");
      closeEnough(row.meanDecisionMs, 1000 * run.mean_decision_sec, "decision");
      const decisions = rawCase.strategies[row.id].decisions;
      let sum = 0;
      let dispatchSum = 0;
      let dispatchCount = 0;
      decisions.forEach(function (decision) {
        sum += decision.computation_sec;
        if (decision.wait) {
          sawWait = true;
        } else {
          dispatchSum += decision.computation_sec;
          dispatchCount += 1;
        }
      });
      const meanMs = decisions.length === 0 ? 0 : (1000 * sum) / decisions.length;
      closeEnough(row.meanDecisionMs, meanMs, "replay decisions");
      if (dispatchCount !== decisions.length && dispatchCount > 0) {
        const withoutWaits = (1000 * dispatchSum) / dispatchCount;
        assert.ok(Math.abs(withoutWaits - row.meanDecisionMs) > 1e-9);
      }
    });
    const frame = playback.frameAt(model, playback.latestReturnMin(model));
    assert.equal(frame.complete, true);
    assert.equal(frame.metrics.difference.title, playback.DIFFERENCE_TITLE);
    const earlier = playback.reduce(
      playback.reduce(playback.createPlayback(model), { type: "seek", timeMin: frame.endMin }),
      { type: "seek", timeMin: 0 },
    );
    assert.equal(earlier.frame.metrics, null);
    earlier.frame.panels.forEach(function (panel) {
      assert.deepEqual(panel.counts, playback.deliveryCounts(model, panel.id, 0));
      assert.equal(panel.counts.delivered <= frame.panels.find(function (item) {
        return item.id === panel.id;
      }).counts.delivered, true);
    });
  });
  assert.equal(sawWait, true);
});

test("a bad schema is rejected", function () {
  assert.throws(
    function () {
      playback.prepareDocument({ schema: "other", cases: [] });
    },
    function (error) {
      return error.code === "schema";
    },
  );
});
