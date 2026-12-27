import {
  MAX_ROOM_POINTS,
  extractSogPreviewUrl,
  isGzipBytes,
  parseSpzBytes,
} from '@/lib/twin/room-splat-loader';

function encodeSigned24LE(out: Uint8Array, offset: number, val: number): void {
  const v = val & 0xffffff;
  out[offset] = v & 0xff;
  out[offset + 1] = (v >> 8) & 0xff;
  out[offset + 2] = (v >> 16) & 0xff;
}

function buildTestSpzBuffer(
  points: Array<{ x: number; y: number; z: number; a: number; r: number; g: number; b: number }>,
  fractionalBits = 8,
  version = 2
): Uint8Array {
  const n = points.length;
  const total = 16 + n * 9 + n + n * 3;
  const buf = new Uint8Array(total);
  const view = new DataView(buf.buffer);
  view.setUint32(0, 0x5053474e, true); // "NGSP"
  view.setUint32(4, version, true);
  view.setUint32(8, n, true);
  buf[12] = 0; // shDegree
  buf[13] = fractionalBits;
  const scale = Math.pow(2, fractionalBits);
  const posBase = 16;
  const alphaBase = posBase + n * 9;
  const colBase = alphaBase + n;

  points.forEach((p, i) => {
    encodeSigned24LE(buf, posBase + i * 9, Math.round(p.x * scale));
    encodeSigned24LE(buf, posBase + i * 9 + 3, Math.round(p.y * scale));
    encodeSigned24LE(buf, posBase + i * 9 + 6, Math.round(p.z * scale));
    buf[alphaBase + i] = p.a;
    buf[colBase + i * 3] = p.r;
    buf[colBase + i * 3 + 1] = p.g;
    buf[colBase + i * 3 + 2] = p.b;
  });
  return buf;
}

describe('room-splat-loader', () => {
  it('parses valid SPZ v2 points, centers coordinates, and clamps RGB/alpha', () => {
    const raw = buildTestSpzBuffer([
      { x: -1.0, y: 0.0, z: 2.0, a: 255, r: 255, g: 128, b: 0 },
      { x: 1.0, y: 0.0, z: 2.0, a: 128, r: 128, g: 128, b: 128 },
    ]);
    const cloud = parseSpzBytes(raw);
    expect(cloud.version).toBe(2);
    expect(cloud.pointCount).toBe(2);
    // Centered around mean (0, 0, 2)
    expect(cloud.positions[0]).toBeCloseTo(-1.0, 2);
    expect(cloud.positions[3]).toBeCloseTo(1.0, 2);
    expect(cloud.positions[2]).toBeCloseTo(0.0, 2);
    expect(cloud.alphas[0]).toBeCloseTo(1.0, 2);
    expect(cloud.alphas[1]).toBeCloseTo(128 / 255, 2);
    expect(cloud.colors[0]).toBeGreaterThan(0.8);
    expect(cloud.colors[2]).toBeLessThan(0.2);
    expect(cloud.radius).toBeCloseTo(1.0, 2);
  });

  it('rejects bad magic, truncated buffers, unsupported version, and huge point counts', () => {
    expect(() => parseSpzBytes(new Uint8Array(8))).toThrow(/truncated/i);

    const badMagic = buildTestSpzBuffer([{ x: 0, y: 0, z: 0, a: 255, r: 128, g: 128, b: 128 }]);
    badMagic[0] = 0x00;
    expect(() => parseSpzBytes(badMagic)).toThrow(/magic/i);

    const badVer = buildTestSpzBuffer([{ x: 0, y: 0, z: 0, a: 255, r: 128, g: 128, b: 128 }], 8, 9);
    expect(() => parseSpzBytes(badVer)).toThrow(/version/i);

    const truncated = buildTestSpzBuffer([
      { x: 0, y: 0, z: 0, a: 255, r: 128, g: 128, b: 128 },
    ]).slice(0, 20);
    expect(() => parseSpzBytes(truncated)).toThrow(/truncated/i);

    const huge = new Uint8Array(16);
    const view = new DataView(huge.buffer);
    view.setUint32(0, 0x5053474e, true);
    view.setUint32(4, 2, true);
    view.setUint32(8, MAX_ROOM_POINTS + 1, true);
    expect(() => parseSpzBytes(huge)).toThrow(/cap/i);
  });

  it('detects gzip magic and safely extracts PlayCanvas .sog preview URLs', () => {
    expect(isGzipBytes(new Uint8Array([0x1f, 0x8b, 0x08]))).toBe(true);
    expect(isGzipBytes(new Uint8Array([0x4e, 0x47, 0x53]))).toBe(false);

    const okJson = new TextEncoder().encode(JSON.stringify({ preview_url: 'preview.webp' }));
    expect(extractSogPreviewUrl(okJson, 'https://cdn.example.com/scenes/h/room.sog')).toBe(
      'https://cdn.example.com/scenes/h/preview.webp'
    );

    const evilJson = new TextEncoder().encode(
      JSON.stringify({ preview_url: 'javascript:alert(1)' })
    );
    expect(extractSogPreviewUrl(evilJson, 'https://cdn.example.com/scenes/h/room.sog')).toBeNull();
  });
});
