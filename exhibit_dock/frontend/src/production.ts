/** Pure helpers for the production step and the redaction editor (no React, no fetch). */
import type { DocSummary, RedactionBox } from './api';

/** A page's size in PDF points (from `/parts`). */
export interface PageSize {
  width: number;
  height: number;
}

/** A rectangle in image (screen) pixels: origin top-left, y grows downward. */
export interface PixelRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** A box's position in PDF points: origin bottom-left, y grows upward, x0 < x1, y0 < y1. */
export interface PdfRect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);
const round2 = (value: number) => Math.round(value * 100) / 100;

/**
 * Image pixels to PDF points. `image` is the size the page is drawn at (any scale, any dpi);
 * the drag may go either way and past the edge: the result is normalised and clamped to the page.
 */
export function pixelsToPdf(rect: PixelRect, image: PageSize, page: PageSize): PdfRect {
  const sx = page.width / image.width;
  const sy = page.height / image.height;
  const left = clamp(Math.min(rect.left, rect.right), 0, image.width);
  const right = clamp(Math.max(rect.left, rect.right), 0, image.width);
  const top = clamp(Math.min(rect.top, rect.bottom), 0, image.height);
  const bottom = clamp(Math.max(rect.top, rect.bottom), 0, image.height);
  return {
    x0: round2(left * sx),
    x1: round2(right * sx),
    y0: round2(page.height - bottom * sy),
    y1: round2(page.height - top * sy),
  };
}

/** PDF points back to image pixels at the size the page is drawn at. */
export function pdfToPixels(box: PdfRect, image: PageSize, page: PageSize): PixelRect {
  const sx = image.width / page.width;
  const sy = image.height / page.height;
  return {
    left: box.x0 * sx,
    right: box.x1 * sx,
    top: (page.height - box.y1) * sy,
    bottom: (page.height - box.y0) * sy,
  };
}

/** A box as percentages of the page, for an overlay that scales with the image. */
export function pdfToPercent(box: PdfRect, page: PageSize) {
  return {
    left: (box.x0 / page.width) * 100,
    top: ((page.height - box.y1) / page.height) * 100,
    width: ((box.x1 - box.x0) / page.width) * 100,
    height: ((box.y1 - box.y0) / page.height) * 100,
  };
}

/** The smallest box worth keeping, in points (the server refuses under 2). */
export const MIN_BOX_POINTS = 4;

export function bigEnough(box: PdfRect): boolean {
  return box.x1 - box.x0 >= MIN_BOX_POINTS && box.y1 - box.y0 >= MIN_BOX_POINTS;
}

/** The Bates label a page gets: prefix + the number zero-padded to `padding` digits. */
export function batesLabel(prefix: string, number: number, padding: number): string {
  const digits = Number.isFinite(number) && number >= 0 ? String(Math.trunc(number)) : '0';
  const width = Number.isFinite(padding) ? Math.max(0, Math.trunc(padding)) : 0;
  return `${prefix.trim().toUpperCase()}${digits.padStart(width, '0')}`;
}

/** What a production would hold, and what still blocks it. */
export interface Readiness {
  produce: number;
  redact: number;
  /** "Needs redaction" documents with no box drawn: building is refused until each has one. */
  missing: DocSummary[];
  ready: boolean;
}

export function readiness(docs: DocSummary[]): Readiness {
  const produce = docs.filter((d) => d.decision === 'produce').length;
  const redacting = docs.filter((d) => d.decision === 'redact');
  const missing = redacting.filter((d) => !d.redactions);
  return { produce, redact: redacting.length, missing, ready: produce + redacting.length > 0 && missing.length === 0 };
}

/** Same box (for change tracking): position and reason. */
export function sameBoxes(a: RedactionBox[], b: RedactionBox[]): boolean {
  if (a.length !== b.length) return false;
  const key = (x: RedactionBox) => `${x.part}/${x.page}/${x.x0}/${x.y0}/${x.x1}/${x.y1}/${x.reason}`;
  const left = a.map(key).sort();
  const right = b.map(key).sort();
  return left.every((k, i) => k === right[i]);
}
