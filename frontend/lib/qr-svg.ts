/**
 * Pure TypeScript QR Code Model 2 generator (Byte mode, ECC level L, Versions 1..8, up to 192 bytes).
 * Zero external dependencies — secrets never leave the browser.
 */

// ECC-L table: [totalCodewords, ecCodewordsPerBlock, dataBlocksGroup1, dataCwGroup1, dataBlocksGroup2, dataCwGroup2]
const VERSION_L_TABLE: Readonly<Record<number, readonly [number, number, number, number, number, number]>> = {
  1: [26, 7, 1, 19, 0, 0],
  2: [44, 10, 1, 34, 0, 0],
  3: [70, 15, 1, 55, 0, 0],
  4: [100, 20, 1, 80, 0, 0],
  5: [134, 26, 1, 108, 0, 0],
  6: [172, 18, 2, 68, 0, 0],
  7: [196, 20, 2, 78, 0, 0],
  8: [242, 24, 2, 97, 0, 0],
};

const ALIGN_POS: Readonly<Record<number, readonly number[]>> = {
  1: [],
  2: [6, 18],
  3: [6, 22],
  4: [6, 26],
  5: [6, 30],
  6: [6, 34],
  7: [6, 22, 38],
  8: [6, 24, 42],
};

// GF(256) with primitive polynomial 0x11D
const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i += 1) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i += 1) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGeneratorPoly(degree: number): Uint8Array {
  let poly = new Uint8Array([1]);
  for (let i = 0; i < degree; i += 1) {
    const next = new Uint8Array(poly.length + 1);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j += 1) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function rsRemainder(data: Uint8Array, ecLen: number): Uint8Array {
  const gen = rsGeneratorPoly(ecLen);
  const rem = new Uint8Array(ecLen);
  for (let i = 0; i < data.length; i += 1) {
    const factor = data[i] ^ rem[0];
    rem.copyWithin(0, 1);
    rem[ecLen - 1] = 0;
    for (let j = 0; j < ecLen; j += 1) {
      rem[j] ^= gfMul(gen[j + 1], factor);
    }
  }
  return rem;
}

function pickVersion(byteLen: number): number {
  for (let v = 1; v <= 8; v += 1) {
    const [, , b1, c1, b2, c2] = VERSION_L_TABLE[v];
    const capBits = (b1 * c1 + b2 * c2) * 8;
    const neededBits = 4 + 8 + byteLen * 8; // Byte mode + 8-bit count (v1..9)
    if (neededBits <= capBits) return v;
  }
  throw new Error('QR payload exceeds version 8 byte capacity (192 bytes).');
}

function buildCodewords(bytes: Uint8Array, version: number): Uint8Array {
  const [, ecLen, b1, c1, b2, c2] = VERSION_L_TABLE[version];
  const totalData = b1 * c1 + b2 * c2;
  const bits: number[] = [];
  const pushBits = (val: number, len: number) => {
    for (let i = len - 1; i >= 0; i -= 1) bits.push((val >> i) & 1);
  };
  pushBits(0b0100, 4); // Byte mode
  pushBits(bytes.length, 8);
  for (let i = 0; i < bytes.length; i += 1) pushBits(bytes[i], 8);
  const rem = totalData * 8 - bits.length;
  pushBits(0, Math.min(4, rem));
  while (bits.length % 8 !== 0) bits.push(0);

  const data = new Uint8Array(totalData);
  for (let i = 0; i < bits.length / 8; i += 1) {
    let byte = 0;
    for (let j = 0; j < 8; j += 1) byte = (byte << 1) | bits[i * 8 + j];
    data[i] = byte;
  }
  const pads = [0xec, 0x11];
  for (let i = bits.length / 8; i < totalData; i += 1) {
    data[i] = pads[(i - bits.length / 8) % 2];
  }

  const blocks: Uint8Array[] = [];
  const ecs: Uint8Array[] = [];
  let offset = 0;
  for (let i = 0; i < b1; i += 1) {
    const blk = data.slice(offset, offset + c1);
    offset += c1;
    blocks.push(blk);
    ecs.push(rsRemainder(blk, ecLen));
  }
  for (let i = 0; i < b2; i += 1) {
    const blk = data.slice(offset, offset + c2);
    offset += c2;
    blocks.push(blk);
    ecs.push(rsRemainder(blk, ecLen));
  }

  const out: number[] = [];
  const maxBlk = Math.max(...blocks.map((b) => b.length));
  for (let i = 0; i < maxBlk; i += 1) {
    for (const b of blocks) if (i < b.length) out.push(b[i]);
  }
  for (let i = 0; i < ecLen; i += 1) {
    for (const e of ecs) out.push(e[i]);
  }
  return Uint8Array.from(out);
}

function formatBits(mask: number): number {
  // ECC-L indicator = 01
  const data = (0b01 << 3) | mask;
  let rem = data << 10;
  const poly = 0x537;
  for (let i = 14; i >= 10; i -= 1) {
    if ((rem >> i) & 1) rem ^= poly << (i - 10);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function versionBits(version: number): number {
  let rem = version << 12;
  const poly = 0x1f25;
  for (let i = 17; i >= 12; i -= 1) {
    if ((rem >> i) & 1) rem ^= poly << (i - 12);
  }
  return (version << 12) | rem;
}

function maskCond(mask: number, r: number, c: number): boolean {
  switch (mask) {
    case 0: return (r + c) % 2 === 0;
    case 1: return r % 2 === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

export function encodeQrMatrix(text: string): boolean[][] {
  const bytes = new TextEncoder().encode(text);
  const version = pickVersion(bytes.length);
  const size = 17 + version * 4;
  const cw = buildCodewords(bytes, version);

  const base: (boolean | null)[][] = Array.from({ length: size }, () => Array<boolean | null>(size).fill(null));
  const isFunc: boolean[][] = Array.from({ length: size }, () => Array<boolean>(size).fill(false));
  const setFunc = (r: number, c: number, v: boolean) => {
    if (r >= 0 && r < size && c >= 0 && c < size) {
      base[r][c] = v;
      isFunc[r][c] = true;
    }
  };

  // Finder patterns + separators
  const drawFinder = (tr: number, tc: number) => {
    for (let dr = -1; dr <= 7; dr += 1) {
      for (let dc = -1; dc <= 7; dc += 1) {
        const inside = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark =
          inside &&
          (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFunc(tr + dr, tc + dc, dark);
      }
    }
  };
  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  // Timing patterns
  for (let i = 8; i < size - 8; i += 1) {
    if (!isFunc[6][i]) setFunc(6, i, i % 2 === 0);
    if (!isFunc[i][6]) setFunc(i, 6, i % 2 === 0);
  }

  // Alignment patterns (skip only the 3 corners overlapping finder patterns; middle ones intersect timing lines)
  const aligns = ALIGN_POS[version];
  const lastAlign = aligns.length - 1;
  for (let ri = 0; ri < aligns.length; ri += 1) {
    for (let ci = 0; ci < aligns.length; ci += 1) {
      if ((ri === 0 && ci === 0) || (ri === 0 && ci === lastAlign) || (ri === lastAlign && ci === 0)) {
        continue;
      }
      const ar = aligns[ri];
      const ac = aligns[ci];
      for (let dr = -2; dr <= 2; dr += 1) {
        for (let dc = -2; dc <= 2; dc += 1) {
          const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
          setFunc(ar + dr, ac + dc, dark);
        }
      }
    }
  }

  // Dark module + reserve format areas
  setFunc(size - 8, 8, true);
  for (let i = 0; i <= 8; i += 1) {
    if (!isFunc[8][i]) setFunc(8, i, false);
    if (!isFunc[i][8]) setFunc(i, 8, false);
  }
  for (let i = 0; i < 8; i += 1) {
    setFunc(8, size - 1 - i, false);
    if (i < 7) setFunc(size - 1 - i, 8, false);
  }

  // Reserve version info areas (v >= 7)
  if (version >= 7) {
    const vb = versionBits(version);
    for (let i = 0; i < 18; i += 1) {
      const bit = ((vb >> i) & 1) === 1;
      const a = size - 11 + (i % 3);
      const b = Math.floor(i / 3);
      setFunc(b, a, bit);
      setFunc(a, b, bit);
    }
  }

  // Place data bits in zig-zag columns
  let bitIdx = 0;
  let upward = true;
  for (let col = size - 1; col > 0; col -= 2) {
    if (col === 6) col -= 1;
    for (let step = 0; step < size; step += 1) {
      const r = upward ? size - 1 - step : step;
      for (let dx = 0; dx < 2; dx += 1) {
        const c = col - dx;
        if (isFunc[r][c]) continue;
        const byteIdx = bitIdx >> 3;
        const bit = byteIdx < cw.length ? ((cw[byteIdx] >> (7 - (bitIdx & 7))) & 1) === 1 : false;
        base[r][c] = bit;
        bitIdx += 1;
      }
    }
    upward = !upward;
  }

  const placeFormat = (grid: boolean[][], mask: number) => {
    const fb = formatBits(mask);
    for (let i = 0; i < 15; i += 1) {
      const bit = ((fb >> i) & 1) === 1;
      if (i < 6) grid[i][8] = bit;
      else if (i < 8) grid[i + 1][8] = bit;
      else grid[size - 15 + i][8] = bit;

      if (i < 8) grid[8][size - 1 - i] = bit;
      else if (i < 9) grid[8][7] = bit;
      else grid[8][14 - i] = bit;
    }
  };

  // Pick mask with lowest run-length + balance penalty
  let bestGrid: boolean[][] | null = null;
  let bestScore = Infinity;
  for (let m = 0; m < 8; m += 1) {
    const grid = base.map((row, r) =>
      row.map((cell, c) => {
        const val = Boolean(cell);
        return isFunc[r][c] ? val : val !== maskCond(m, r, c);
      })
    );
    placeFormat(grid, m);
    let score = 0;
    let dark = 0;
    for (let r = 0; r < size; r += 1) {
      let run = 1;
      for (let c = 0; c < size; c += 1) {
        if (grid[r][c]) dark += 1;
        if (c > 0 && grid[r][c] === grid[r][c - 1]) {
          run += 1;
          if (run === 5) score += 3;
          else if (run > 5) score += 1;
        } else run = 1;
      }
    }
    for (let c = 0; c < size; c += 1) {
      let run = 1;
      for (let r = 1; r < size; r += 1) {
        if (grid[r][c] === grid[r - 1][c]) {
          run += 1;
          if (run === 5) score += 3;
          else if (run > 5) score += 1;
        } else run = 1;
      }
    }
    const pct = (dark * 100) / (size * size);
    score += Math.floor(Math.abs(pct - 50) / 5) * 10;
    if (score < bestScore) {
      bestScore = score;
      bestGrid = grid;
    }
  }
  return bestGrid!;
}

export function renderQrSvgPath(matrix: boolean[][]): { viewBox: number; d: string } {
  const quiet = 4;
  const n = matrix.length;
  const parts: string[] = [];
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      if (matrix[r][c]) {
        parts.push(`M${c + quiet},${r + quiet}h1v1h-1z`);
      }
    }
  }
  return { viewBox: n + quiet * 2, d: parts.join('') };
}
