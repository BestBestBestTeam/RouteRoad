import assert from 'node:assert/strict';
import { test } from 'node:test';
import { drawRouteLane, prepareRouteLanes } from '../src/components/map/routeLanes.ts';

const line = (id, coordinates) => ({
  id,
  positions: coordinates.map(([x, y]) => ({ x, y })),
});

function draw(lines, scale = 1) {
  return prepareRouteLanes(lines).map((lane) =>
    drawRouteLane(lane, scale).map(({ x, y }) => [x, y]),
  );
}

test('a shared road separates routes in both directions and keeps spacing on zoom', () => {
  const lines = [
    line('a', [
      [0, 0],
      [100, 0],
    ]),
    line('b', [
      [100, 0],
      [0, 0],
    ]),
    line('c', [
      [0, 0],
      [0, 0],
      [100, 0],
      [0, 0],
    ]),
  ];

  assert.deepEqual(draw(lines), [
    [
      [0, -6],
      [100, -6],
    ],
    [
      [100, 0],
      [0, 0],
    ],
    [
      [0, 6],
      [100, 6],
      [0, 6],
    ],
  ]);
  assert.equal(draw(lines, 2)[2][1][1] - draw(lines, 2)[1][1][1], 12);
});

test('lanes stay on the same side of each other through a turn', () => {
  const a = line('a', [
    [0, 0],
    [100, 0],
    [100, 100],
  ]);
  const b = line('b', [
    [100, 100],
    [100, 0],
    [0, 0],
  ]);
  const [first, second] = draw([a, b]);

  assert.deepEqual(first, [
    [0, -3],
    [103, -3],
    [103, 100],
  ]);
  assert.deepEqual(second, [
    [97, 100],
    [97, 3],
    [0, 3],
  ]);
});

test('a partial overlap splits the longer segment at both boundaries', () => {
  const [first, second] = draw([
    line('a', [
      [0, 0],
      [100, 0],
    ]),
    line('b', [
      [25, 0],
      [60, 0],
      [75, 0],
    ]),
  ]);

  assert.deepEqual(first, [
    [0, 0],
    [17, 0],
    [25, -3],
    [60, -3],
    [75, -3],
    [83, 0],
    [100, 0],
  ]);
  assert.deepEqual(second, [
    [25, 3],
    [60, 3],
    [75, 3],
  ]);
});

test('roads that simply cross or run close by keep their centerlines', () => {
  const [first, second, third] = draw([
    line('a', [
      [0, 0],
      [100, 0],
    ]),
    line('b', [
      [50, -100],
      [50, 0],
      [50, 100],
    ]),
    line('c', [
      [0, 10],
      [100, 10],
    ]),
  ]);

  assert.deepEqual(first, [
    [0, 0],
    [50, 0],
    [100, 0],
  ]);
  assert.deepEqual(second, [
    [50, -100],
    [50, 0],
    [50, 100],
  ]);
  assert.deepEqual(third, [
    [0, 10],
    [100, 10],
  ]);
});
