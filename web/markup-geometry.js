/* Geometry for the markup tools: boxes, moving and scaling a drawing, callout arrows, and what a selection rectangle takes.
   Positions are page fractions from the top left unless a function says it works in page points. */
export const GEOMETRY = ['rect', 'points', 'tips', 'quads', 'paths'];
export const clamp = v => Math.min(1, Math.max(0, v));
export const round = v => Math.round(v * 1e5) / 1e5;
export const copy = value => JSON.parse(JSON.stringify(value));

export function geometryOf(m) {
  const g = {};
  for (const k of GEOMETRY) if (m[k]) g[k] = copy(m[k]);
  return g;
}
export function eachPoint(g, fn) {
  // Visit every coordinate pair of a geometry and replace it with fn(x, y).
  const out = {};
  if (g.rect) { const a = fn(g.rect[0], g.rect[1]), b = fn(g.rect[2], g.rect[3]); out.rect = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])]; }
  if (g.tips) out.tips = g.tips.map(p => fn(p[0], p[1]));
  if (g.points) out.points = g.points.map(p => fn(p[0], p[1]));
  if (g.quads) out.quads = g.quads.map(q => [0, 2, 4, 6].flatMap(i => fn(q[i], q[i + 1])));
  if (g.paths) out.paths = g.paths.map(path => path.map(p => fn(p[0], p[1])));
  return out;
}
export function boxOf(g, body = false) {
  // Bounding box. With body, a callout's arrows are left out so the handles sit on its text box.
  const xs = [], ys = [];
  eachPoint(body && g.rect ? {rect: g.rect} : g, (x, y) => { xs.push(x); ys.push(y); return [x, y]; });
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}
export function unionBox(boxes) {
  return [Math.min(...boxes.map(b => b[0])), Math.min(...boxes.map(b => b[1])), Math.max(...boxes.map(b => b[2])), Math.max(...boxes.map(b => b[3]))];
}
export function simplify(points, tolerance) {
  // Ramer-Douglas-Peucker: keep the shape of a freehand stroke with far fewer points.
  if (points.length < 3) return points;
  const keep = new Uint8Array(points.length); keep[0] = keep[points.length - 1] = 1;
  const stack = [[0, points.length - 1]];
  while (stack.length) {
    const [a, b] = stack.pop(); let worst = 0, at = -1;
    const [ax, ay] = points[a], [bx, by] = points[b], dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
    for (let i = a + 1; i < b; i++) { const d = Math.abs(dy * (points[i][0] - ax) - dx * (points[i][1] - ay)) / len; if (d > worst) { worst = d; at = i; } }
    if (worst > tolerance) { keep[at] = 1; stack.push([a, at], [at, b]); }
  }
  return points.filter((_, i) => keep[i]);
}
export function snapAngle(from, to, w, h) {
  // Hold a line to the nearest 45 degrees on the sheet. from and to are page fractions of a w by h page.
  const dx = (to[0] - from[0]) * w, dy = (to[1] - from[1]) * h, length = Math.hypot(dx, dy);
  if (!length) return to;
  const angle = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * (Math.PI / 4);
  return [clamp(from[0] + Math.cos(angle) * length / w), clamp(from[1] + Math.sin(angle) * length / h)];
}

// --- callout arrows -------------------------------------------------------------------------------------------
const STUB = 18;                                                // the short straight piece of an arrow where it leaves its text box
export function leader(rect, tip) {
  /* Route of a callout's arrow in page points: where it points, an elbow, and where it meets the text box. A tip
     that lies on the box has nothing to draw, and the route is empty. The server draws the saved arrows with the
     same rule (leader in markup_draw.py); this copy shows them while a box or an arrow is under the pointer. */
  const [x0, y0, x1, y1] = rect, [tx, ty] = tip;
  const dx = tx < x0 ? x0 - tx : tx > x1 ? tx - x1 : 0, dy = ty < y0 ? y0 - ty : ty > y1 ? ty - y1 : 0;      // how far outside the box, each way
  if (!dx && !dy) return [];
  if (dx >= dy) {
    const out = tx < x0 ? -1 : 1, side = out < 0 ? x0 : x1, cy = (y0 + y1) / 2;
    return [[tx, ty], [side + out * Math.min(STUB, dx / 2), cy], [side, cy]];
  }
  const out = ty < y0 ? -1 : 1, edge = out < 0 ? y0 : y1, inset = Math.min(4, (x1 - x0) / 2), foot = Math.min(Math.max(tx, x0 + inset), x1 - inset);
  return foot === tx ? [[tx, ty], [foot, edge]] : [[tx, ty], [foot, edge + out * Math.min(STUB, dy / 2)], [foot, edge]];
}
export function arrowHead(tail, tip, width, share = .9) {
  // The triangle of a line that ends at tip, and where its shaft stops. arrow_head in markup_draw.py is the same.
  const length = Math.hypot(tip[0] - tail[0], tip[1] - tail[1]);
  if (length < 1e-6) return {head: null, end: tip};
  const ux = (tip[0] - tail[0]) / length, uy = (tip[1] - tail[1]) / length, size = Math.min(Math.max(7, 4 * width + 4), length * share), half = size * .36;
  const bx = tip[0] - ux * size, by = tip[1] - uy * size;
  return {head: [tip, [bx - uy * half, by + ux * half], [bx + uy * half, by - ux * half]], end: [tip[0] - ux * size * .8, tip[1] - uy * size * .8]};
}

// --- curves ---------------------------------------------------------------------------------------------------
export function arcThrough(p1, p2, p3) {
  // The circle through three points as {cx, cy, r, start, sweep}, or null when they lie in a line. Angles in radians.
  const [x1, y1] = p1, [x2, y2] = p2, [x3, y3] = p3;
  const d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2));
  const chord = Math.max(Math.hypot(x3 - x1, y3 - y1), Math.hypot(x2 - x1, y2 - y1), Math.hypot(x3 - x2, y3 - y2));
  if (!chord || Math.abs(d) < 1e-9 * chord * chord) return null;
  const s1 = x1 * x1 + y1 * y1, s2 = x2 * x2 + y2 * y2, s3 = x3 * x3 + y3 * y3;
  const cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d, cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d;
  const turn = a => ((a % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
  const start = Math.atan2(y1 - cy, x1 - cx), whole = turn(Math.atan2(y3 - cy, x3 - cx) - start);
  const sweep = turn(Math.atan2(y2 - cy, x2 - cx) - start) <= whole ? whole : whole - 2 * Math.PI;
  return {cx, cy, r: Math.hypot(x1 - cx, y1 - cy), start, sweep};
}
export function arcPoints(arc, steps = 32) {
  const out = [];
  for (let i = 0; i <= steps; i++) { const a = arc.start + arc.sweep * i / steps; out.push([arc.cx + arc.r * Math.cos(a), arc.cy + arc.r * Math.sin(a)]); }
  return out;
}

// --- what a selection rectangle catches -----------------------------------------------------------------------
export function outline(m, w, h) {
  /* The linework of a markup in page points: lines are open or closed runs of points, regions are the solid
     parts that count as touched even when the rectangle sits wholly inside them. arrows holds the route of each
     arrow of a callout, apart from its text box; an arrow the box lies over is the one point it aims at. */
  const px = p => [p[0] * w, p[1] * h], lines = [], regions = [], arrows = [];
  if (m.rect) {
    const r = [m.rect[0] * w, m.rect[1] * h, m.rect[2] * w, m.rect[3] * h];
    const corners = [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]];
    if (m.type === 'ellipse') {
      const ring = [];
      for (let i = 0; i < 48; i++) { const t = i / 48 * 2 * Math.PI; ring.push([(r[0] + r[2]) / 2 + (r[2] - r[0]) / 2 * Math.cos(t), (r[1] + r[3]) / 2 + (r[3] - r[1]) / 2 * Math.sin(t)]); }
      lines.push([...ring, ring[0]]);
      if (m.fill) regions.push(ring);
    } else {
      lines.push([...corners, corners[0]]);
      if (m.fill || ['text', 'callout', 'stamp', 'image'].includes(m.type)) regions.push(corners);
    }
    for (const tip of m.tips || []) { const route = leader(r, px(tip)); arrows.push(route.length ? route : [px(tip)]); }
  }
  if (m.points) {
    const pts = m.points.map(px), closed = ['polygon', 'area'].includes(m.type);
    if (m.type === 'count') for (const p of pts) lines.push([p]);
    else if (m.type === 'radius' && pts.length === 3 && arcThrough(...pts)) lines.push(arcPoints(arcThrough(...pts)));
    else lines.push(closed ? [...pts, pts[0]] : pts);
    if (closed && m.fill) regions.push(pts);
  }
  for (const q of m.quads || []) { const ring = [0, 2, 4, 6].map(i => [q[i] * w, q[i + 1] * h]); lines.push([...ring, ring[0]]); regions.push(ring); }
  for (const path of m.paths || []) lines.push(path.map(px));
  return {lines, regions, arrows};
}
const inRect = (p, r) => p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3];
function segmentHitsRect(a, b, r) {
  // Liang-Barsky: does the segment from a to b pass through rectangle r?
  let t0 = 0, t1 = 1;
  const dx = b[0] - a[0], dy = b[1] - a[1];
  for (const [p, q] of [[-dx, a[0] - r[0]], [dx, r[2] - a[0]], [-dy, a[1] - r[1]], [dy, r[3] - a[1]]]) {
    if (p === 0) { if (q < 0) return false; continue; }
    const t = q / p;
    if (p < 0) { if (t > t1) return false; if (t > t0) t0 = t; } else { if (t < t0) return false; if (t < t1) t1 = t; }
  }
  return true;
}
function inPolygon(p, ring) {
  let found = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [ax, ay] = ring[i], [bx, by] = ring[j];
    if ((ay > p[1]) !== (by > p[1]) && p[0] < (bx - ax) * (p[1] - ay) / (by - ay) + ax) found = !found;
  }
  return found;
}
export function caught(m, w, h, box, crossing) {
  /* What a selection rectangle takes of a markup, as {body, tips}. box is [left, top, right, bottom] in page
     points. A crossing rectangle takes whatever it touches; otherwise it takes what lies wholly inside it. body
     is the markup itself, which for a callout is its text box. The arrows of a callout are taken one by one, and
     tips lists the numbers of those that are. */
  const {lines, regions, arrows} = outline(m, w, h);
  if (!crossing) {
    const inside = line => line.every(p => inRect(p, box));
    return {body: lines.length > 0 && lines.every(inside), tips: arrows.flatMap((line, i) => inside(line) ? [i] : [])};
  }
  // A wide stroke is touched at its edge, not only its centre line.
  const pad = Math.max(Number(m.width) || 0, m.type === 'count' ? (Number(m.size) || 10) * 1.24 : 0) / 2;
  const r = [box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad];
  const touched = line => line.length === 1 ? inRect(line[0], r) : line.some((p, i) => i && segmentHitsRect(line[i - 1], p, r));
  return {body: lines.some(touched) || regions.some(ring => inPolygon([box[0], box[1]], ring)), tips: arrows.flatMap((line, i) => touched(line) ? [i] : [])};
}
