// Flags laid over country shapes. Images: flag-icons 7.5.0 (MIT licence, github.com/lipis/flag-icons; its licence
// file is kept beside the sprite). One sprite holds every flag at 128 x 96 pixels (scripts/build_flag_sprite.py):
// one image and its index, decoded off the main thread. Only a flag drawn wider than its cell gets its 4:3 SVG from
// jsDelivr, which costs a request and a parse each.
const SVG = a2 => `https://cdn.jsdelivr.net/npm/flag-icons@7.5.0/flags/4x3/${a2}.svg`;
const DATA = new URL('../data/maps/flags/', import.meta.url);
const images = new Map(); // a2 -> SVG Image (null once it has failed)
let sheet; // not asked for yet; then {} while loading, { img, w, h, cells: { a2: [x, y] } }, or { failed: true }
let redraw = () => {}; // the onLoad of the last drawFlags

function loadSheet() {
  sheet = {};
  const get = (name, read) => fetch(new URL(name, DATA)).then(r => (r.ok ? read(r) : Promise.reject(new Error(`${name} returned ${r.status}`))));
  // A browser without createImageBitmap ends in "failed", which draws every flag from its SVG as before.
  Promise.all([get('sprite.json', r => r.json()), get('sprite.webp', r => r.blob()).then(b => createImageBitmap(b))])
    .then(([index, img]) => { sheet = { ...index, img }; }, e => { console.warn(e); sheet = { failed: true }; })
    .then(() => redraw());
}

// The SVG once it has loaded; ask starts the request.
function svg(a2, ask) {
  let img = images.get(a2);
  if (img === undefined && ask) {
    img = new Image();
    img.decoding = 'async';
    img.onload = () => redraw();
    img.onerror = () => { images.set(a2, null); redraw(); };
    img.src = SVG(a2);
    images.set(a2, img);
  }
  return img?.complete && img.naturalWidth ? img : null;
}

// Forgets a sprite and SVGs that failed, so the next drawFlags asks for them again.
export function retryFlags() {
  if (sheet?.failed) sheet = undefined;
  for (const [a2, img] of images) if (!img) images.delete(a2);
}

// While the globe moves an SVG flag up to 1024 pixels wide is drawn from a bitmap of the next power-of-two width, so
// the SVG is not rasterised afresh at every size. The bitmaps go when the globe stops; at rest the SVG itself is drawn.
const bitmaps = new Map(); // a2 -> canvas
function bitmap(a2, img, w) {
  const W = 2 ** Math.ceil(Math.log2(Math.max(16, w)));
  let c = bitmaps.get(a2);
  if (!c || c.width !== W) {
    c = document.createElement('canvas');
    c.width = W; c.height = Math.round(W * img.naturalHeight / img.naturalWidth);
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    bitmaps.set(a2, c);
  }
  return c;
}

// Each flag fills the bounding box of the country's main body ("cover", centred), clipped to the whole country,
// so a country's outlying islands show the part of the flag that falls over them.
// items: [{ shape, core, a2 }]; bounds(core) gives the screen box, clip(shape) clips the context to the shape.
// onLoad is called when an image arrives or fails. Returns { pending, failed }: the flags in view that this frame
// left blank because their image is still loading, or did not load (retryFlags asks again).
export function drawFlags(ctx, items, bounds, clip, onLoad, moving) {
  redraw = onLoad;
  if (!sheet) loadSheet();
  if (!moving) bitmaps.clear();
  const px = ctx.getTransform().a; // device pixels per CSS pixel
  const state = { pending: 0, failed: 0 };
  for (const { shape, core, a2 } of items) {
    if (!a2) continue;
    const [[x0, y0], [x1, y1]] = bounds(core);
    const w = x1 - x0, h = y1 - y0;
    if (!(w > 1 && h > 1)) continue;
    const dw = Math.max(w, h * 4 / 3), dh = dw * 3 / 4; // every flag is 4:3
    const cell = sheet.cells?.[a2];
    // The SVG for a flag wider than its cell, or with no cell once the sprite has answered; asked for at rest only.
    const img = (cell ? dw * px > sheet.w : sheet.cells || sheet.failed) ? svg(a2, !moving) : null;
    if (!img && !cell) { state[images.get(a2) === null ? 'failed' : 'pending']++; continue; }
    const x = x0 + (w - dw) / 2, y = y0 + (h - dh) / 2;
    ctx.save();
    clip(shape);
    if (img) ctx.drawImage(moving && dw * px <= 1024 ? bitmap(a2, img, dw * px) : img, x, y, dw, dh);
    else {
      ctx.imageSmoothingQuality = 'medium'; // a cell drawn at a third of its size shows jagged edges at the default
      ctx.drawImage(sheet.img, cell[0], cell[1], sheet.w, sheet.h, x, y, dw, dh);
    }
    ctx.restore();
  }
  return state;
}
