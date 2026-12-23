interface Point {
  x: number;
  y: number;
}

interface Vertex extends Point {
  id: number;
}

interface Edge {
  from: Vertex;
  to: Vertex;
  routes: Set<string>;
}

interface SharedEdge {
  edge: Edge;
  from?: Vertex;
}

interface LaneSegment {
  to: Vertex;
  offset: Point;
}

// Допуск в проекции Leaflet на zoom 20 учитывает округление координат OSRM.
export const LANE_PROJECTION_ZOOM = 20;
const MATCH_TOLERANCE = 2;
const LANE_SPACING = 6;
const TRANSITION_LENGTH = 8;
const CENTER: Point = { x: 0, y: 0 };

function subtract(a: Point, b: Point): Point {
  return { x: a.x - b.x, y: a.y - b.y };
}

function dot(a: Point, b: Point): number {
  return a.x * b.x + a.y * b.y;
}

function firstVertexAtX(vertices: Vertex[], x: number) {
  let low = 0;
  let high = vertices.length;

  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    const vertex = vertices[mid];

    if (vertex && vertex.x < x) {
      low = mid + 1;
    } else {
      high = mid;
    }
  }

  return low;
}

/** У одной линии граница участка может находиться между вершинами другой. */
function splitEdge(from: Vertex, to: Vertex, vertices: Vertex[]): Vertex[] {
  const delta = subtract(to, from);
  const lengthSquared = dot(delta, delta);
  const length = Math.sqrt(lengthSquared);
  const xLimit = Math.max(from.x, to.x) + MATCH_TOLERANCE;
  const first = firstVertexAtX(vertices, Math.min(from.x, to.x) - MATCH_TOLERANCE);
  const interior: { vertex: Vertex; along: number }[] = [];

  for (let i = first; i < vertices.length; i++) {
    const vertex = vertices[i];

    if (!vertex || vertex.x > xLimit) {
      break;
    }

    const displacement = subtract(vertex, from);
    const along = dot(displacement, delta) / lengthSquared;
    const across = Math.abs(delta.x * displacement.y - delta.y * displacement.x) / length;

    if (along > 0 && along < 1 && across <= MATCH_TOLERANCE) {
      interior.push({ vertex, along });
    }
  }

  return [...interior.sort((a, b) => a.along - b.along).map(({ vertex }) => vertex), to];
}

function edgeKey(a: Vertex, b: Vertex) {
  return a.id < b.id ? `${a.id}/${b.id}` : `${b.id}/${a.id}`;
}

/** Общий участок ориентируется целиком, чтобы полосы не менялись местами на повороте. */
function orientSharedEdges(edges: SharedEdge[]) {
  const neighbors = new Map<number, SharedEdge[]>();

  for (const shared of edges) {
    for (const { id } of [shared.edge.from, shared.edge.to]) {
      const adjacent = neighbors.get(id) ?? [];

      adjacent.push(shared);
      neighbors.set(id, adjacent);
    }
  }

  function walk(start: SharedEdge, from: Vertex) {
    let current: SharedEdge | undefined = start;

    while (current && !current.from) {
      current.from = from;
      from = current.edge.from === from ? current.edge.to : current.edge.from;

      const adjacent = neighbors.get(from.id);

      current = adjacent?.length === 2 ? adjacent.find((shared) => !shared.from) : undefined;
    }
  }

  for (const shared of edges) {
    for (const endpoint of [shared.edge.from, shared.edge.to]) {
      if (neighbors.get(endpoint.id)?.length !== 2) {
        walk(shared, endpoint);
      }
    }
  }

  // Замкнутый участок не имеет крайней вершины.
  for (const shared of edges) {
    walk(shared, shared.edge.from);
  }
}

export function prepareRouteLanes(lines: ReadonlyArray<{ id: string; positions: Point[] }>) {
  const byCoordinate = new Map<string, Vertex>();
  const paths = lines.map(({ id, positions }) => ({
    id,
    vertices: positions.map((point) => {
      const key = `${point.x}/${point.y}`;
      const existing = byCoordinate.get(key);

      if (existing) {
        return existing;
      }

      const vertex = { x: point.x, y: point.y, id: byCoordinate.size };

      byCoordinate.set(key, vertex);

      return vertex;
    }),
  }));
  const vertices = Array.from(byCoordinate.values()).sort((a, b) => a.x - b.x);
  const edges = new Map<string, Edge>();
  const splitPaths = paths.map(({ id, vertices: path }) => {
    const steps: { edge: Edge; to: Vertex }[] = [];

    for (const [i, end] of path.entries()) {
      let from = path[i - 1];

      if (!from || from === end) {
        continue;
      }

      for (const to of splitEdge(from, end, vertices)) {
        const key = edgeKey(from, to);
        const edge = edges.get(key) ?? { from, to, routes: new Set<string>() };

        edge.routes.add(id);
        edges.set(key, edge);
        steps.push({ edge, to });
        from = to;
      }
    }

    return { id, start: path[0], steps };
  });
  const sharedByRoutes = new Map<string, { routeIds: string[]; shared: SharedEdge[] }>();

  for (const edge of edges.values()) {
    if (edge.routes.size > 1) {
      const routeIds = Array.from(edge.routes).sort();
      const key = JSON.stringify(routeIds);
      const group = sharedByRoutes.get(key) ?? { routeIds, shared: [] };

      group.shared.push({ edge });
      sharedByRoutes.set(key, group);
    }
  }

  const offsets = new Map<Edge, Map<string, Point>>();

  for (const { routeIds, shared } of sharedByRoutes.values()) {
    orientSharedEdges(shared);

    for (const { edge, from } of shared) {
      const delta = subtract(edge.to, edge.from);
      const length = Math.hypot(delta.x, delta.y);
      const direction = from === edge.from ? 1 : -1;
      const lanes = routeIds.map((id, i): [string, Point] => {
        const offset = (i - (routeIds.length - 1) / 2) * LANE_SPACING * direction;

        return [id, { x: (-delta.y / length) * offset, y: (delta.x / length) * offset }];
      });

      offsets.set(edge, new Map(lanes));
    }
  }

  return splitPaths.map(({ id, start, steps }) => ({
    start,
    segments: steps.map(({ edge, to }): LaneSegment => ({
      to,
      offset: offsets.get(edge)?.get(id) ?? CENTER,
    })),
  }));
}

function addOffset(point: Point, offset: Point, scale: number): Point {
  return { x: point.x + offset.x * scale, y: point.y + offset.y * scale };
}

function approach(point: Point, neighbor: Point, scale: number): Point {
  const delta = subtract(neighbor, point);
  const length = Math.hypot(delta.x, delta.y);

  return addOffset(point, delta, Math.min(0.5, (TRANSITION_LENGTH * scale) / length));
}

function join(
  from: Point,
  at: Point,
  to: Point,
  before: Point,
  after: Point,
  scale: number,
): Point[] {
  const beforeSize = dot(before, before);
  const afterSize = dot(after, after);

  if (beforeSize === 0 && afterSize === 0) {
    return [at];
  }

  if (beforeSize === 0) {
    return [approach(at, from, scale), addOffset(at, after, scale)];
  }

  if (afterSize === 0) {
    return [addOffset(at, before, scale), approach(at, to, scale)];
  }

  const turn = 1 + dot(before, after) / beforeSize;

  if (Math.abs(beforeSize - afterSize) < 1e-6 && turn >= 0.5) {
    return [addOffset(at, { x: before.x + after.x, y: before.y + after.y }, scale / turn)];
  }

  // На резком повороте короткий скос удерживает обводку рядом с дорогой.
  return [addOffset(at, before, scale), addOffset(at, after, scale)];
}

export function drawRouteLane(
  { start, segments }: ReturnType<typeof prepareRouteLanes>[number],
  scale: number,
): Point[] {
  const first = segments[0];

  if (!start || !first) {
    return [];
  }

  const points = [addOffset(start, first.offset, scale)];
  let from = start;

  for (const [i, { to, offset }] of segments.entries()) {
    const next = segments[i + 1];

    if (next) {
      points.push(...join(from, to, next.to, offset, next.offset, scale));
    } else {
      points.push(addOffset(to, offset, scale));
    }

    from = to;
  }

  return points;
}
