// Run: node --test tests/plan.test.js   (pytest runs it too, see test_finder.py)
const test = require("node:test"), assert = require("node:assert");
const { km, plans, best, routeLinks } = require("../src/iteka/plan.js");

const home = [51.15, 71.43];
const at = (kmNorth) => ({ at: [51.15 + kmNorth / 111.32, 71.43] });
const drug = (o) => ({ offers: new Map(Object.entries(o).map(([i, p]) => [+i, p])) });

test("one medicine: price and distance together", () => {
  const ph = [at(0.5), at(1), at(5)], w = [drug({ 0: 1500, 1: 1000, 2: 950 })];
  assert.deepEqual(plans(home, ph, w, 100, 300).map((p) => p.stops[0]), [1, 2, 0]);
  assert.equal(plans(home, ph, w, 0, 300)[0].stops[0], 2); // only price counts
});

test("a second stop only when it saves enough", () => {
  const ph = [at(1), at(1.1)], w = [drug({ 0: 1000, 1: 1400 }), drug({ 0: 1000, 1: 600 })];
  assert.deepEqual(plans(home, ph, w, 100, 300)[0].stops, [0, 1]); // saves 400
  assert.equal(plans(home, ph, w, 100, 500)[0].stops.length, 1);
});

test("two stops when no pharmacy has everything", () => {
  const top = plans(home, [at(1), at(2)], [drug({ 0: 500 }), drug({ 1: 700 })], 100, 300)[0];
  assert.deepEqual([top.stops, top.found, top.sum], [[0, 1], 2, 1200]);
  assert.ok(Math.abs(top.route - 4) < 0.01); // 1 there, 1 more, 2 back
});

test("a medicine nobody sells is reported, not fatal", () => {
  const top = plans(home, [at(1)], [drug({ 0: 500 }), drug({})], 100, 300)[0];
  assert.deepEqual([top.found, top.sum], [1, 500]);
});

test("the shown trips are different, and one has a single stop", () => {
  const ph = [1, 2, 3, 4, 5, 6].map(at);
  const w = [drug({ 0: 100, 1: 900, 2: 900, 3: 900 }), drug({ 0: 5000, 1: 101, 2: 102, 3: 103 })];
  const shown = best(plans(home, ph, w, 10, 50), 5);
  const pairs = shown.filter((p) => p.stops.length === 2).flatMap((p) => p.stops);
  assert.equal(new Set(pairs).size, pairs.length);
  assert.ok(shown.some((p) => p.stops.length === 1));
});

test("route links: each map has its own coordinate order", () => {
  const links = routeLinks([[51.16, 71.47], [51.1409, 71.4505]], "astana");
  assert.equal(decodeURIComponent(links["2GIS"]),
    "https://2gis.kz/astana/directions/points/71.470000,51.160000|71.450500,51.140900");
  assert.equal(links["Yandex Maps"],
    "https://yandex.kz/maps/?rtext=51.160000,71.470000~51.140900,71.450500");
});

test("same result as trying everything by hand, on 200 random lists", () => {
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let t = 0; t < 200; t++) {
    const ph = Array.from({ length: 8 }, () => ({ at: [51.1 + rnd() / 10, 71.4 + rnd() / 10] }));
    const w = Array.from({ length: 3 }, () => drug(Object.fromEntries(
      ph.map((_, i) => [i, Math.round(500 + rnd() * 2000)]).filter(() => rnd() < 0.6))));
    let bestFound = 0, bestTotal = Infinity;
    for (let a = 0; a < 8; a++) for (let b = a; b < 8; b++) {
      const got = w.map((d) => Math.min(d.offers.get(a) ?? Infinity, d.offers.get(b) ?? Infinity)).filter(isFinite);
      const route = km(home, ph[a].at) + km(ph[a].at, ph[b].at) + km(ph[b].at, home);
      const total = got.reduce((x, y) => x + y, 0) + 50 * route + (a === b ? 0 : 300);
      if (got.length > bestFound || (got.length === bestFound && total < bestTotal)) [bestFound, bestTotal] = [got.length, total];
    }
    if (!bestFound) continue;
    const top = plans(home, ph, w, 100, 300)[0];
    assert.equal(top.found, bestFound);
    assert.ok(Math.abs(top.total - bestTotal) < 1e-6, `list ${t}: ${top.total} vs ${bestTotal}`);
  }
});

// --- Road distances: a fake 2GIS where every road is twice the straight line,
// except to the pharmacy across the river: five times.
const { fetchLegs, missingLegs, byRoad } = require("../src/iteka/road.js");

function fake2gis(far = []) {
  const server = { calls: [], units: 0 };
  server.ask = async (url, request) => {
    const q = JSON.parse(request.body), p = q.points.map((x) => [x.lat, x.lon]);
    server.calls.push({ url, q }); server.units += q.sources.length * q.targets.length;
    return { status: 200, ok: true, json: async () => ({ routes: q.targets.map((t) => {
      const river = far.some((f) => f[0] === p[t][0]);
      const d = km(p[0], p[t]) * (river ? 5 : 2);
      return { source_id: 0, target_id: t, status: "OK", distance: Math.round(d * 1000), duration: Math.round(d * 120) };
    }) }) };
  };
  return server;
}

test("the road can change the winner", async () => {
  const ph = [at(1), at(1.4)], w = [drug({ 0: 1000, 1: 1000 })];
  const where = (i) => (i === "me" ? home : ph[i].at), cache = new Map();
  const trips = best(plans(home, ph, w, 100, 300), 8);
  assert.equal(trips[0].stops[0], 0);
  await fetchLegs(trips, where, "driving", cache, "k", fake2gis([ph[0].at]).ask);
  const road = byRoad(trips, where, "driving", cache, 100, 300);
  assert.equal(road[0].stops[0], 1);
  assert.ok(Math.abs(road[0].route - 5.6) < 0.01); // 1.4 km * 2, there and back
  assert.ok(Math.abs(road[0].min - 11.2) < 0.1);
});

test("calculations are spent once, and never for nothing", async () => {
  const ph = [at(1), at(2), at(3)], server = fake2gis(), cache = new Map();
  const where = (i) => (i === "me" ? home : ph[i].at);
  const trips = [{ stops: [0] }, { stops: [0, 1] }, { stops: [2] }];
  // me->0, me->1, me->2 and 0->1
  assert.equal(await fetchLegs(trips, where, "driving", cache, "k", server.ask), 4);
  assert.equal(server.units, 4);
  assert.equal(await fetchLegs(trips, where, "driving", cache, "k", server.ask), 0);
  assert.equal(missingLegs(trips, where, "walking", cache).size, 2); // other values on foot
});

test("a bad key gives a clear message, without showing the key", async () => {
  const ask = async () => ({ status: 403, ok: false });
  await assert.rejects(fetchLegs([{ stops: [0] }], () => home, "driving", new Map(), "SECRET", ask),
    (e) => /refused the key/.test(e.message) && !/SECRET/.test(e.message));
});

test("a trip without a road goes last", async () => {
  const ph = [at(1), at(2)], cache = new Map(), where = (i) => (i === "me" ? home : ph[i].at);
  const trips = [{ stops: [0], found: 1, sum: 500 }, { stops: [1], found: 1, sum: 900 }];
  const ask = async () => ({ status: 200, ok: true, json: async () => ({ routes: [
    { target_id: 1, status: "ROUTE_NOT_FOUND" }, { target_id: 2, status: "OK", distance: 4000, duration: 600 }] }) });
  await fetchLegs(trips, where, "driving", cache, "k", ask);
  const road = byRoad(trips, where, "driving", cache, 100, 300);
  assert.deepEqual([road[0].stops, road[1].noRoad], [[1], true]);
});
