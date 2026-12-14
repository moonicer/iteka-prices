// Real road distance and time for a few shortlisted trips, from the 2GIS
// Distance Matrix API. Tested with a fake server in tests/plan.test.js.
//
// The free key allows 1,000 calculations in total, for one month. One
// calculation = one start and one end. So: only the shortlist, only the legs
// those trips use, each leg once, and the way back counts as the way there.
// 8 trips cost at most 24.

const API = "https://routing.api.2gis.com/get_dist_matrix?version=2.0&key=";

// The legs of a trip, as [from, to]; "me" is home, numbers are pharmacies.
function legsOf(trip) {
  const [a, b] = trip.stops;
  return b === undefined ? [["me", a]] : [["me", a], [a, b], ["me", b]];
}

// Known legs live in `cache` (Map). The key has the coordinates and the way of
// travel, so a new home or "walking" is never answered with an old value.
function legKey(from, to, how) {
  return [how, ...from, ...to].join(",");
}

function missingLegs(trips, at, how, cache) {
  const groups = new Map(); // start -> its ends: one request per start
  for (const trip of trips) for (const [from, to] of legsOf(trip)) {
    if (cache.has(legKey(at(from), at(to), how))) continue;
    if (!groups.has(from)) groups.set(from, new Set());
    groups.get(from).add(to);
  }
  return groups;
}

// Asks 2GIS for the missing legs. Returns how many calculations were spent.
async function fetchLegs(trips, at, how, cache, key, ask = fetch) {
  let spent = 0;
  for (const [from, ends] of missingLegs(trips, at, how, cache)) {
    const to = [...ends], points = [from, ...to].map(at);
    const reply = await ask(API + encodeURIComponent(key), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        points: points.map(([lat, lon]) => ({ lat, lon })),
        sources: [0], targets: to.map((_, i) => i + 1), transport: how,
      }),
    });
    if (reply.status === 403) throw new Error("2GIS refused the key: wrong, expired or used up");
    if (reply.status === 429) throw new Error("2GIS says: too many requests, try again later");
    if (!reply.ok) throw new Error(`2GIS answered with error ${reply.status}`);
    spent += to.length;
    for (const r of (await reply.json()).routes ?? []) {
      const leg = r.status === "OK" ? { km: r.distance / 1000, min: r.duration / 60 } : null;
      cache.set(legKey(points[0], points[r.target_id], how), leg); // null: no road there
    }
  }
  return spent;
}

// The same trips ranked by road. Trips 2GIS found no road for go last.
function byRoad(trips, at, how, cache, perKm, perStop) {
  return trips.map((t) => {
    const legs = legsOf(t).map(([a, b]) => cache.get(legKey(at(a), at(b), how)));
    if (legs.some((l) => !l)) return { ...t, total: Infinity, noRoad: true };
    const twice = t.stops.length === 1 ? 2 : 1; // there and back on the same road
    const sum = (k) => twice * legs.reduce((s, l) => s + l[k], 0);
    const route = sum("km");
    return { ...t, route, min: sum("min"),
      total: t.sum + (perKm * route) / 2 + perStop * (t.stops.length - 1) };
  }).sort((x, y) => y.found - x.found || x.total - y.total);
}

if (typeof module !== "undefined") module.exports = { fetchLegs, missingLegs, byRoad };
