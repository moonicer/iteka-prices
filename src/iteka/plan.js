// Where to buy a whole list in one trip. Pure functions, tested by
// tests/plan.test.js; finder.py puts this file into the page.
//
// A trip is home -> pharmacy -> home, or home -> A -> B -> home. Its total is
//   the medicines + perKm * (half the route) + perStop for a second stop.
// Half the route, so one stop 2 km away counts as 2 km, not 4.

// Straight line. The middle latitude, so that A to B equals B to A.
function km(a, b) {
  const lat = ((a[0] + b[0]) / 2) * (Math.PI / 180);
  return 111.32 * Math.hypot(a[0] - b[0], (a[1] - b[1]) * Math.cos(lat));
}

// pharmacies: [{at: [lat, lon], ...}]; wanted: [{offers: Map(pharmacy index -> price)}]
// Every pair of pharmacies is compared, so the best trip is never missed.
function plans(me, pharmacies, wanted, perKm, perStop) {
  const used = [...new Set(wanted.flatMap((w) => [...w.offers.keys()]))];
  const home = new Map(used.map((i) => [i, km(me, pharmacies[i].at)]));
  const price = used.map((i) => wanted.map((w) => w.offers.get(i) ?? Infinity));
  const make = (stops, per, route) => {
    let sum = 0, found = 0;
    for (const p of per) if (p < Infinity) { sum += p; found++; }
    return { stops, sum, found, route, total: sum + (perKm * route) / 2 + perStop * (stops.length - 1) };
  };
  const all = [];
  used.forEach((i, a) => {
    all.push(make([i], price[a], 2 * home.get(i)));
    if (wanted.length < 2) return;
    for (let b = a + 1; b < used.length; b++) {
      const j = used[b], A = price[a], B = price[b];
      // A second stop must be needed for at least one medicine, and so must the first.
      let needA = false, needB = false;
      for (let k = 0; k < wanted.length; k++) {
        if (A[k] < B[k]) needA = true;
        if (B[k] < A[k]) needB = true;
      }
      if (!needA || !needB) continue;
      const route = home.get(i) + km(pharmacies[i].at, pharmacies[j].at) + home.get(j);
      all.push(make([i, j], A.map((p, k) => Math.min(p, B[k])), route));
    }
  });
  // A trip that finds more of the list always goes first.
  return all.sort((x, y) => y.found - x.found || x.total - y.total || x.route - y.route);
}

// The n best trips that are really different: without this, all five could be
// the same pharmacy plus five different second stops. The best one-stop trip is
// always among them, for comparison.
function best(sorted, n) {
  const out = [], seen = new Set();
  for (const p of sorted) {
    if (out.length === n) break;
    if (p.stops.length === 2 && p.stops.some((s) => seen.has(s))) continue;
    if (p.stops.length === 2) p.stops.forEach((s) => seen.add(s));
    out.push(p);
  }
  const single = sorted.find((p) => p.stops.length === 1);
  if (single && !out.includes(single)) out[out.length - 1] = single;
  return out;
}

// Links that open home -> stop(s) as a route. Checked by hand on 2026-12-14.
// Mind the order: 2GIS wants longitude first, Yandex latitude first.
// 2GIS needs the city in the link, or it shows the map of Almaty. Only cities
// whose name in the link was checked are listed.
const IN_2GIS = ["astana", "almaty"];
function routeLinks(points, city) {
  const n = (x) => x.toFixed(6);
  return {
    "2GIS": "https://2gis.kz/" + (IN_2GIS.includes(city) ? city + "/" : "") + "directions/points/" +
      encodeURIComponent(points.map((p) => `${n(p[1])},${n(p[0])}`).join("|")),
    "Yandex Maps": "https://yandex.kz/maps/?rtext=" +
      points.map((p) => `${n(p[0])},${n(p[1])}`).join("~"),
  };
}

if (typeof module !== "undefined") module.exports = { km, plans, best, routeLinks };
