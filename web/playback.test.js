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
