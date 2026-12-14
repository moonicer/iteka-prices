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
