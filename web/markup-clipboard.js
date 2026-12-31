/* Copying markups between sheets and programs, and getting pasted pictures ready for the server. */
import {GEOMETRY, clamp, round, copy, geometryOf, eachPoint, boxOf, unionBox} from './markup-geometry.js';

export const MIME = 'application/x-markzeropdf-markups';        // carries copied markups on the system clipboard
const CONTENT = ['type', 'variant', 'text', 'subtext', 'stamp', 'image', 'color', 'fill', 'width', 'opacity', 'size', 'dashed', 'fit', 'unit', 'precision', 'comment'];
const OPTIONAL = ['text', 'subtext', 'comment', 'unit'];        // an empty one means the same as leaving it out
const NAMES = {highlight: 'Highlight', pen: 'Pen stroke', arrow: 'Arrow', line: 'Line', rectangle: 'Rectangle', ellipse: 'Ellipse', cloud: 'Cloud',
  polyline: 'Polyline', polygon: 'Polygon', stamp: 'Stamp', image: 'Picture'};
const MAX_BYTES = 10 * 1024 * 1024, MAX_SIDE = 10000;           // what the server accepts for one picture

export function fieldsOf(m) {
  // Everything needed to draw the same markup again, on this sheet or another.
  const out = {};
  for (const k of [...CONTENT, ...GEOMETRY]) if (m[k] !== undefined && m[k] !== null && !(OPTIONAL.includes(k) && !m[k])) out[k] = copy(m[k]);
  if (m.pdf_note !== undefined) out.pdf_note = m.pdf_note;
  if (m.calibration) out.calibration = copy(m.calibration);
  if (m.stamp) delete out.color;                                // an image stamp has no ink of its own
  return out;
}
export function describe(rows) {
  // What another program receives when markups are copied: their words, one markup to a line.
  return rows.map(m => m.measure ? (m.text ? m.text + ': ' : '') + m.measure.text : m.text || NAMES[m.type] || m.type).join('\n');
}
export const sameText = (a, b) => a.replace(/\r\n?/g, '\n').trim() === b.replace(/\r\n?/g, '\n').trim();

export function packClip(rows, w, h) {
  // Positions are kept in page points, so a copy lands at its true size on a sheet of any size. Links to comments stay behind.
  return {app: 'markzeropdf', version: 1, text: describe(rows), items: rows.map(m => {
    const {comment, pdf_note, calibration, ...fields} = fieldsOf(m);
    return {...fields, ...eachPoint(geometryOf(m), (x, y) => [x * w, y * h])};
  })};
}
export function readClip(text) {
  // Copied markups from the clipboard or from this browser's memory, or null when the text is something else.
  if (!text) return null;
  try {
    const clip = JSON.parse(text);
    const sound = clip?.app === 'markzeropdf' && clip.version === 1 && typeof clip.text === 'string' && Array.isArray(clip.items) && clip.items.length > 0 &&
      clip.items.every(item => item && typeof item.type === 'string' && GEOMETRY.some(k => Array.isArray(item[k])));
    return sound ? clip : null;
  } catch { return null; }
}
export function placeClip(clip, w, h, {at = null, shift = 0} = {}) {
  /* The copied markups as new ones for a page of w by h points, in the layout they were copied in. With at
     they are centred on that page fraction. Otherwise they keep their place, moved down and right by shift
     points so a copy never hides its original. A group larger than the page is scaled down to fit it. */
  const [x0, y0, x1, y1] = unionBox(clip.items.map(item => boxOf(geometryOf(item))));
  const fit = Math.min(1, w / (x1 - x0 || 1), h / (y1 - y0 || 1)), wide = (x1 - x0) * fit, tall = (y1 - y0) * fit;
  const dx = Math.min(w - wide, Math.max(0, at ? at[0] * w - wide / 2 : x0 + shift)) - x0;
  const dy = Math.min(h - tall, Math.max(0, at ? at[1] * h - tall / 2 : y0 + shift)) - y0;
  return clip.items.map(item => {
    const body = copy(item);
    for (const k of GEOMETRY) delete body[k];
    return {...body, ...eachPoint(geometryOf(item), (x, y) => [round(clamp(((x - x0) * fit + x0 + dx) / w)), round(clamp(((y - y0) * fit + y0 + dy) / h))])};
  });
}

export async function copyText(text) {
  // Put plain text on the system clipboard outside a copy keystroke. Returns whether it worked.
  try { await navigator.clipboard.writeText(text); return true; } catch { /* not a secure page, or not allowed: use the older way */ }
  const area = document.createElement('textarea');
  area.value = text; area.setAttribute('readonly', ''); area.style.cssText = 'position:fixed;left:-9999px;top:0';
  document.body.append(area); area.select();
  try { return document.execCommand('copy'); } catch { return false; } finally { area.remove(); }
}

// --- pictures -------------------------------------------------------------------------------------------------
export function pictureIn(data) {
  // The first picture in a paste or a drop, or null.
  for (const file of data?.files || []) if (file.type.startsWith('image/')) return file;
  for (const item of data?.items || []) if (item.kind === 'file' && item.type.startsWith('image/')) return item.getAsFile();
  return null;
}
const base64 = blob => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(',')[1]);
  reader.onerror = () => reject(Error('The picture could not be read.'));
  reader.readAsDataURL(blob);
});
export async function pictureForUpload(blob, name = '') {
  /* The server keeps PNG and JPEG pictures up to 10 MB. A PNG that already fits is sent untouched. Anything else
     the browser can show is redrawn here: other formats become PNG, a photo is turned the way its camera held
     it and loses the camera's private details, and a picture that is too large is scaled down until it fits. */
  const label = name.replace(/\.[a-z0-9]{1,5}$/i, '').trim() || 'Picture';
  const url = URL.createObjectURL(blob), picture = new Image();
  try { picture.src = url; await picture.decode(); }
  catch { throw Error('This picture could not be read. Save it as PNG or JPEG and try again.'); }
  finally { URL.revokeObjectURL(url); }
  const wide = picture.naturalWidth, tall = picture.naturalHeight;
  if (!wide || !tall) throw Error('This picture has no size of its own. Save it as PNG or JPEG and try again.');
  if (blob.type === 'image/png' && blob.size <= MAX_BYTES && Math.max(wide, tall) <= MAX_SIDE) return {name: label, content: await base64(blob)};
  const kind = blob.type === 'image/jpeg' ? 'image/jpeg' : 'image/png';
  let share = Math.min(1, MAX_SIDE / Math.max(wide, tall));
  for (let attempt = 0; attempt < 12; attempt++, share *= .75) {
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(wide * share)); canvas.height = Math.max(1, Math.round(tall * share));
    canvas.getContext('2d').drawImage(picture, 0, 0, canvas.width, canvas.height);
    const drawn = await new Promise(resolve => canvas.toBlob(resolve, kind, .92));
    if (!drawn) break;
    if (drawn.size <= MAX_BYTES) return {name: label, content: await base64(drawn)};
  }
  throw Error('This picture is too large to place on a sheet. Make it smaller and try again.');
}
