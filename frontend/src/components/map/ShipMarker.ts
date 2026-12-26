/* Leaflet layers that draw thousands of ships on one canvas, from cached sprites. */
import L from "leaflet";
import { BADGE_RADIUS, drawBadge, drawDot, drawShip, type ShipBadge, type ShipDrawing } from "./shipDrawing";

/** Ships are simple dots below this zoom, and silhouettes from it on. */
export const SILHOUETTE_MIN_ZOOM = 9;
const BADGE_MIN_ZOOM = 12;
// Drawn length by zoom, relative to zoom 11
const LENGTH_SCALE: Record<number, number> = { 9: 0.7, 10: 0.85, 11: 1, 12: 1.15, 13: 1.3 };
const MAX_LENGTH_SCALE = 1.5;
const MIN_SHIP_LENGTH = 10;
const EMPHASIS_MIN_LENGTH = 30;
// How far from its centre a ship can be tapped; the nearest ship wins, so this can be generous
const HIT_RADIUS_MOUSE = 10;
const HIT_RADIUS_TOUCH = 20;
const SPRITE_SCALE = 2; // Leaflet draws at 2x on sharp screens, so sprites are copied 1:1
const SPRITE_MARGIN = 6;
const MAX_SPRITES = 2000;
// Ships are turned inside their sprite: without a GPU, copying a turned picture is 15 times slower
const BOW_STEP_DEG = 10;

export interface ShipLook extends Omit<ShipDrawing, "length" | "highlighted"> {
  /** Drawn length at zoom 11, and the dot radius when zoomed out. */
  length: number;
  dot: number;
  /** Draw order: 0 = largest ships, drawn first. */
  rank: number;
  /** Where the bow points in degrees; null = unknown, drawn pointing up. */
  bow: number | null;
  opacity: number;
  badge: ShipBadge | null;
  anomaly: boolean;
  /** "selected" also gets a ring; "pair" is one ship of a highlighted STS event; "dim" is the rest. */
  emphasis: "selected" | "pair" | "dim" | null;
}

const RANK_PAIR = 7;
const RANK_SELECTED = 8;

const sprites = new Map<string, HTMLCanvasElement>();

function sprite(key: string, width: number, height: number, draw: (ctx: CanvasRenderingContext2D) => void) {
  let canvas = sprites.get(key);
  if (!canvas) {
    if (sprites.size >= MAX_SPRITES) sprites.clear();
    canvas = document.createElement("canvas");
    canvas.width = Math.ceil(width * SPRITE_SCALE);
    canvas.height = Math.ceil(height * SPRITE_SCALE);
    const ctx = canvas.getContext("2d", { willReadFrequently: true })!; // Kept in plain memory: far cheaper to copy from
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.scale(SPRITE_SCALE, SPRITE_SCALE);
    draw(ctx);
    sprites.set(key, canvas);
  }
  return canvas;
}

function stamp(ctx: CanvasRenderingContext2D, image: HTMLCanvasElement, x: number, y: number) {
  const width = image.width / SPRITE_SCALE;
  const height = image.height / SPRITE_SCALE;
  ctx.drawImage(image, x - width / 2, y - height / 2, width, height);
}

const isEmphasised = (look: Pick<ShipLook, "emphasis">) => look.emphasis === "selected" || look.emphasis === "pair";

/** Length in px at this zoom; null = drawn as a dot. */
export function drawnLength(look: Pick<ShipLook, "length" | "emphasis">, zoom: number): number | null {
  const level = Math.round(zoom);
  const emphasised = isEmphasised(look);
  if (look.emphasis === "dim" || (level < SILHOUETTE_MIN_ZOOM && !emphasised)) return null;
  const scale = level < SILHOUETTE_MIN_ZOOM ? LENGTH_SCALE[SILHOUETTE_MIN_ZOOM] : (LENGTH_SCALE[level] ?? MAX_LENGTH_SCALE);
  const length = Math.max(MIN_SHIP_LENGTH, Math.round(look.length * scale));
  return emphasised ? Math.max(EMPHASIS_MIN_LENGTH, Math.round(length * 1.2)) : length;
}

function paint(ctx: CanvasRenderingContext2D, look: ShipLook, x: number, y: number, length: number | null, zoom: number) {
  const { kind, color, sanction = null } = look;
  ctx.globalAlpha = look.opacity;
  if (length === null) {
    const image = sprite(`dot|${color}|${look.dot}|${sanction}`, look.dot * 2 + 4, look.dot * 2 + 4, (c) =>
      drawDot(c, color, look.dot, sanction),
    );
    stamp(ctx, image, x, y);
  } else {
    const fill = look.fill === null ? null : Math.round(look.fill * 10) / 10;
    const highlighted = isEmphasised(look);
    const bow = (Math.round((look.bow ?? 0) / BOW_STEP_DEG) * BOW_STEP_DEG) % 360;
    const side = length + SPRITE_MARGIN * 2;
    const image = sprite(`${kind}|${color}|${length}|${fill}|${sanction}|${highlighted}|${bow}`, side, side, (c) => {
      c.rotate((bow * Math.PI) / 180);
      drawShip(c, { kind, color, length, fill, sanction, highlighted });
    });
    stamp(ctx, image, x, y);
  }
  ctx.globalAlpha = 1;

  const reach = length === null ? look.dot : length / 2;
  if (look.emphasis === "selected") {
    ctx.beginPath();
    ctx.arc(x, y, reach + 7, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(255, 255, 255, 0.95)";
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  if (length === null || (zoom < BADGE_MIN_ZOOM && look.emphasis !== "selected")) return;
  const aside = reach * 0.7 + 3;
  if (look.badge) {
    const badge = look.badge;
    const image = sprite(`badge|${badge}`, BADGE_RADIUS * 2 + 4, BADGE_RADIUS * 2 + 4, (c) => drawBadge(c, badge));
    stamp(ctx, image, x + aside, y + aside);
  }
  if (look.anomaly) {
    ctx.beginPath();
    ctx.arc(x + aside, y - aside, 2.5, 0, Math.PI * 2);
    ctx.fillStyle = "#fde047";
    ctx.fill();
    ctx.strokeStyle = "#0f172a";
    ctx.lineWidth = 1;
    ctx.stroke();
  }
}

/* Leaflet's canvas renderer calls the underscore methods below; its types do not include them. */

export interface ShipMarker extends L.CircleMarker {
  look: ShipLook;
  setLook(look: ShipLook): void;
  /** New look and place with a single redraw, for the replay. */
  moveTo(latlng: L.LatLngExpression, look: ShipLook): void;
  /** Px from the centre to the end of the drawn ship. */
  reach(): number;
}

const ShipMarkerClass = L.CircleMarker.extend({
  initialize(this: any, latlng: L.LatLngExpression, look: ShipLook, options: L.CircleMarkerOptions) {
    (L.CircleMarker.prototype as any).initialize.call(this, latlng, options);
    this.look = look;
  },

  setLook(this: any, look: ShipLook) {
    this.look = look;
    this.redraw();
  },

  moveTo(this: any, latlng: L.LatLngExpression, look: ShipLook) {
    this.look = look;
    this.setLatLng(latlng);
  },

  reach(this: any) {
    return this._length === null ? this.look.dot : this._length / 2;
  },

  // Runs on every zoom, so the size follows the zoom without any work per ship in React
  _updateBounds(this: any) {
    this._length = drawnLength(this.look, this._map.getZoom());
    const ring = this.look.emphasis === "selected" ? 10 : 6;
    const reach = this.reach() + ring;
    this._radius = reach + (this.look.badge || this.look.anomaly ? BADGE_RADIUS : 0);
    const corner = L.point(this._radius, this._radius);
    this._pxBounds = L.bounds(this._point.subtract(corner), this._point.add(corner));
  },

  _updatePath(this: any) {
    const renderer = this._renderer;
    if (!renderer._drawing || this._empty()) return;
    paint(renderer._ctx, this.look, this._point.x, this._point.y, this._length, this._map.getZoom());
  },

  _containsPoint(this: any, point: L.Point) {
    return point.distanceTo(this._point) <= Math.max(this._renderer._hitRadius, (this._length ?? 0) / 2);
  },
});

export function shipMarker(latlng: L.LatLngExpression, look: ShipLook, options: L.CircleMarkerOptions): ShipMarker {
  return new (ShipMarkerClass as any)(latlng, look, options);
}

const drawRank = ({ emphasis, rank }: ShipLook) =>
  emphasis === "selected" ? RANK_SELECTED : emphasis === "pair" ? RANK_PAIR : rank;

const ShipCanvasClass = L.Canvas.extend({
  onAdd(this: any) {
    this._hitRadius = window.matchMedia("(pointer: coarse)").matches ? HIT_RADIUS_TOUCH : HIT_RADIUS_MOUSE;
    (L.Canvas.prototype as any).onAdd.call(this);
  },

  // As in Leaflet, but the largest ships first, so that small ones stay visible on top of them
  _draw(this: any) {
    if (this._drawnZoom !== this._map.getZoom()) sprites.clear(); // They are of another size
    this._drawnZoom = this._map.getZoom();
    const bounds = this._redrawBounds;
    const ctx: CanvasRenderingContext2D = this._ctx;
    const byRank: any[][] = Array.from({ length: RANK_SELECTED + 1 }, () => []);
    for (let order = this._drawFirst; order; order = order.next) {
      const ship = order.layer;
      if (!bounds || ship._pxBounds?.intersects(bounds)) byRank[drawRank(ship.look)].push(ship);
    }
    ctx.save();
    if (bounds) {
      const size = bounds.getSize();
      ctx.beginPath();
      ctx.rect(bounds.min.x, bounds.min.y, size.x, size.y);
      ctx.clip();
    }
    this._drawing = true;
    for (const ships of byRank) for (const ship of ships) ship._updatePath();
    this._drawing = false;
    ctx.restore();
  },

  _nearestShip(this: any, point: L.Point) {
    let nearest = null;
    let best = Infinity;
    for (let order = this._drawFirst; order; order = order.next) {
      const ship = order.layer;
      if (!ship._point || !ship._containsPoint(point)) continue;
      const distance = point.distanceTo(ship._point);
      if (distance <= best) {
        best = distance;
        nearest = ship;
      }
    }
    return nearest;
  },

  _onClick(this: any, e: MouseEvent) {
    const ship = this._nearestShip(this._map.mouseEventToLayerPoint(e));
    const dragged = ship && e.type === "click" && this._map._draggableMoved(ship);
    this._fireEvent(ship && !dragged ? [ship] : false, e);
  },

  _handleMouseHover(this: any, e: MouseEvent, point: L.Point) {
    if (this._mouseHoverThrottled) return;
    const ship = this._nearestShip(point);
    if (ship !== this._hoveredLayer) {
      this._handleMouseOut(e);
      if (ship) {
        L.DomUtil.addClass(this._container, "leaflet-interactive");
        this._fireEvent([ship], e, "mouseover");
        this._hoveredLayer = ship;
      }
    }
    this._fireEvent(this._hoveredLayer ? [this._hoveredLayer] : false, e);
    this._mouseHoverThrottled = true;
    setTimeout(() => {
      this._mouseHoverThrottled = false;
    }, 32);
  },
});

/** Canvas renderer for ShipMarkers only. */
export function shipCanvas(options: L.RendererOptions): L.Canvas {
  return new (ShipCanvasClass as any)(options);
}
