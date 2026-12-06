import test from "node:test";
import assert from "node:assert/strict";
import { computeSTSCloseContact } from "../src/components/map/utils.ts";

const T0 = Date.parse("2026-12-05T10:00:00Z");
const isoAt = (minutes) => new Date(T0 + minutes * 60_000).toISOString();

test("1. extracts single hysteresis-continuous STS segment across approach, 95m turn, and departure", () => {
  // At lat ~25.715, 0.001 deg lat ~= 111.2m, 0.0002 deg ~= 22.2m, 0.00085 deg ~= 94.5m, 0.0045 deg ~= 500m
  const posA = [
    { time: isoAt(0), latitude: 25.7100, longitude: 55.0900 },   // approach: ~500m south of B
    { time: isoAt(30), latitude: 25.7150, longitude: 55.0910 },  // coupled: ~22m
    { time: isoAt(60), latitude: 25.7160, longitude: 55.0920 },  // swing/turn: ~94.5m (between 75m and 120m -> kept!)
    { time: isoAt(90), latitude: 25.7170, longitude: 55.0930 },  // coupled again: ~17m
    { time: isoAt(120), latitude: 25.7220, longitude: 55.0940 }, // departure: ~400m north of B
  ];
  const posB = [
    { time: isoAt(0), latitude: 25.7145, longitude: 55.0900 },
    { time: isoAt(30), latitude: 25.7152, longitude: 55.0910 },
    { time: isoAt(60), latitude: 25.71685, longitude: 55.0920 },
    { time: isoAt(90), latitude: 25.71715, longitude: 55.0930 },
    { time: isoAt(120), latitude: 25.7184, longitude: 55.0940 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 1);
  assert.equal(res.singlePoints.length, 0);
  const seg = res.segments[0];
  assert.equal(seg.coordsA.length, 3);
  assert.equal(seg.coordsB.length, 3);
  assert.equal(seg.midpoints.length, 3);
  assert.ok(res.minDistanceM !== null && res.minDistanceM < 30, `expected minDistanceM < 30, got ${res.minDistanceM}`);
  assert.equal(res.contactDurationMin, 60); // 30m -> 90m
});

test("2. excludes Vessel B solo drift after Vessel A stops transmitting", () => {
  const posA = [
    { time: isoAt(0), latitude: 25.7150, longitude: 55.0930 },
    { time: isoAt(60), latitude: 25.7148, longitude: 55.0928 },
    { time: isoAt(120), latitude: 25.7145, longitude: 55.0925 },
  ];
  const posB = [
    { time: isoAt(0), latitude: 25.7151, longitude: 55.0930 },
    { time: isoAt(60), latitude: 25.7149, longitude: 55.0928 },
    { time: isoAt(120), latitude: 25.71455, longitude: 55.0925 },
    // Solo drift points after A's last transmission at +120m
    { time: isoAt(180), latitude: 25.7140, longitude: 55.0910 },
    { time: isoAt(240), latitude: 25.7135, longitude: 55.0890 },
    { time: isoAt(300), latitude: 25.7130, longitude: 55.0870 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 1);
  assert.equal(res.segments[0].endMs, T0 + 120 * 60_000);
  assert.equal(res.contactDurationMin, 120);
  assert.equal(res.segments[0].midpoints.length, 3);
});

test("3. produces zero close contact when vessels occupy the same coordinates 5 hours apart", () => {
  const posA = [
    { time: isoAt(0), latitude: 25.7140, longitude: 55.0900 },
    { time: isoAt(30), latitude: 25.7150, longitude: 55.0900 },
    { time: isoAt(60), latitude: 25.7160, longitude: 55.0900 },
  ];
  const posB = [
    { time: isoAt(300), latitude: 25.7140, longitude: 55.0900 },
    { time: isoAt(330), latitude: 25.7150, longitude: 55.0900 },
    { time: isoAt(360), latitude: 25.7160, longitude: 55.0900 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 0);
  assert.equal(res.singlePoints.length, 0);
  assert.equal(res.minDistanceM, null);
  assert.equal(res.contactDurationMin, 0);

  // Also test overlapping time window where vessels cross the same spot 5h apart while both remain active
  const crossA = [
    { time: isoAt(0), latitude: 25.7150, longitude: 55.0900 },
    { time: isoAt(300), latitude: 25.9000, longitude: 55.0900 }, // 20 km north by +300m
  ];
  const crossB = [
    { time: isoAt(0), latitude: 25.5000, longitude: 55.0900 }, // 23.9 km south at t=0
    { time: isoAt(300), latitude: 25.7150, longitude: 55.0900 }, // reaches A's t=0 spot 5h later
  ];
  const crossRes = computeSTSCloseContact(crossA, crossB, { maxInterpGapMs: 6 * 3600_000, maxInterpJumpKm: 30 });
  assert.equal(crossRes.segments.length, 0);
  assert.ok(crossRes.minDistanceM !== null && crossRes.minDistanceM > 10_000);
});

test("4. returns zero close contact for vessels ~2 km apart and preserves minDistanceM", () => {
  // ~2 km apart (0.018 deg lat ~= 2001.5 m)
  const posA = [
    { time: isoAt(0), latitude: 25.2134, longitude: 56.7469 },
    { time: isoAt(60), latitude: 25.2140, longitude: 56.7475 },
    { time: isoAt(120), latitude: 25.2145, longitude: 56.7480 },
  ];
  const posB = [
    { time: isoAt(0), latitude: 25.2314, longitude: 56.7469 },
    { time: isoAt(60), latitude: 25.2320, longitude: 56.7475 },
    { time: isoAt(120), latitude: 25.2325, longitude: 56.7480 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 0);
  assert.equal(res.singlePoints.length, 0);
  assert.equal(res.contactDurationMin, 0);
  assert.ok(
    res.minDistanceM !== null && res.minDistanceM > 1800 && res.minDistanceM < 2200,
    `expected minDistanceM near 2000m, got ${res.minDistanceM}`
  );
});

test("5. breaks contact across >3h AIS blackout gap instead of interpolating across dark periods", () => {
  const posA = [
    { time: isoAt(0), latitude: 25.7150, longitude: 55.0900 },
    { time: isoAt(30), latitude: 25.7152, longitude: 55.0902 },
    // 4-hour AIS blackout for A (30m -> 270m)
    { time: isoAt(270), latitude: 25.7160, longitude: 55.0910 },
    { time: isoAt(300), latitude: 25.7162, longitude: 55.0912 },
  ];
  const posB = [
    { time: isoAt(0), latitude: 25.7151, longitude: 55.0900 },
    { time: isoAt(30), latitude: 25.7153, longitude: 55.0902 },
    { time: isoAt(150), latitude: 25.7156, longitude: 55.0906 }, // mid-blackout report for B
    { time: isoAt(270), latitude: 25.7161, longitude: 55.0910 },
    { time: isoAt(300), latitude: 25.7163, longitude: 55.0912 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 2);
  assert.equal(res.segments[0].endMs, T0 + 30 * 60_000);
  assert.equal(res.segments[1].startMs, T0 + 270 * 60_000);
  assert.equal(res.contactDurationMin, 60); // 30m + 30m, NOT 300m
});

test("6. single simultaneous close fix returns segments: [] and one singlePoint", () => {
  const posA = [
    { time: isoAt(0), latitude: 25.7100, longitude: 55.0900 },  // far (~550m)
    { time: isoAt(60), latitude: 25.7150, longitude: 55.0900 }, // close (~11m)
    { time: isoAt(120), latitude: 25.7200, longitude: 55.0900 }, // far (~550m)
  ];
  const posB = [
    { time: isoAt(0), latitude: 25.7150, longitude: 55.0900 },
    { time: isoAt(60), latitude: 25.7151, longitude: 55.0900 },
    { time: isoAt(120), latitude: 25.7150, longitude: 55.0900 },
  ];

  const res = computeSTSCloseContact(posA, posB);
  assert.equal(res.segments.length, 0);
  assert.equal(res.singlePoints.length, 1);
  assert.equal(res.singlePoints[0].timeMs, T0 + 60 * 60_000);
  assert.ok(res.singlePoints[0].distanceM < 20);
  assert.equal(res.contactDurationMin, 0);
});
