/**
 * Custom room backdrop loader for `.spz` (Niantic v1-v3 Gaussian splat) and `.sog`
 * (PlayCanvas bundled scene JSON / ZIP) files.
 *
 * Uses `@sparkjsdev/spark@0.1.10` (MIT, loaded strictly lazily) for real sorted 3D
 * Gaussian splatting on WebGL2, with graceful fallback to pure Three.js `THREE.Points`
 * (for `.spz` v2/v3) or embedded `.sog` preview images. SPZ v4 (ZSTD multi-stream)
 * is rejected explicitly because Spark 0.1.10 supports SPZ v1-v3 only.
 */

import {
  DynamicQualityGuard,
  loadSparkWorldEngine,
  pickSplatLodBudget,
} from '@/lib/twin/spark-world-engine';

export const MAX_ROOM_SPLAT_BYTES = 25 * 1024 * 1024;
export const MAX_ROOM_POINTS = 250_000;

export async function probeRoomRenderBackend(): Promise<{
  backend: 'spark' | 'three_fallback';
  pointBudget: number;
  qualityGuard: DynamicQualityGuard;
}> {
  const probed = await loadSparkWorldEngine();
  const isMobile =
    typeof navigator !== 'undefined' && /Android|iPhone|iPad|Mobile/i.test(navigator.userAgent);
  return {
    backend: probed.backend,
    pointBudget: pickSplatLodBudget(isMobile ? 'mid_mobile' : 'desktop'),
    qualityGuard: new DynamicQualityGuard({ initialDpr: isMobile ? 1.5 : 2.0 }),
  };
}
const SPZ_MAGIC_LE = 0x5053474e; // ASCII "NGSP"
const SH_C0 = 0.28209479177387814;
const SPZ_COLOR_SCALE = 0.15;

export type RoomFormat = 'spz' | 'sog';

export interface ParsedSpzCloud {
  version: number;
  pointCount: number;
  positions: Float32Array;
  colors: Float32Array;
  alphas: Float32Array;
  radius: number;
}

export interface SpzV4Header {
  magic: number;
  version: 4;
  numPoints: number;
  shDegree: number;
  fractionalBits: number;
  flags: number;
  numStreams: number;
  tocByteOffset: number;
}

export class SpzFormatError extends Error {
  readonly code: 'SPZ_V4_ZSTD_UNSUPPORTED' | 'SPZ_INVALID';
  readonly header?: SpzV4Header;

  constructor(
    message: string,
    code: 'SPZ_V4_ZSTD_UNSUPPORTED' | 'SPZ_INVALID' = 'SPZ_INVALID',
    header?: SpzV4Header
  ) {
    super(message);
    this.name = 'SpzFormatError';
    this.code = code;
    this.header = header;
  }
}

export function parseSpzV4Header(rawBytes: Uint8Array): SpzV4Header {
  if (rawBytes.byteLength < 32) {
    throw new SpzFormatError('SPZ v4 buffer truncated (< 32-byte plaintext header)');
  }
  const view = new DataView(rawBytes.buffer, rawBytes.byteOffset, rawBytes.byteLength);
  const magic = view.getUint32(0, true);
  if (magic !== SPZ_MAGIC_LE) {
    throw new SpzFormatError(`Invalid SPZ magic 0x${magic.toString(16)}`);
  }
  const version = view.getUint32(4, true);
  if (version !== 4) {
    throw new SpzFormatError(`Expected SPZ version 4, got ${version}`);
  }
  return {
    magic,
    version: 4,
    numPoints: view.getUint32(8, true),
    shDegree: rawBytes[12],
    fractionalBits: rawBytes[13],
    flags: rawBytes[14],
    numStreams: rawBytes[15],
    tocByteOffset: view.getUint32(16, true),
  };
}

export interface CustomRoomHandle {
  pointCount: number;
  notice?: string;
  setPointerOffset(x: number, y: number): void;
  setReducedMotion(reduced: boolean): void;
  dispose(): void;
}

export interface CustomRoomMountOptions {
  format: RoomFormat;
  url: string;
  signal: AbortSignal;
  onReady?: (pointCount: number) => void;
  onFallbackImage?: (imageUrl: string) => void;
  onNotice?: (message: string) => void;
  onError?: (reason: string) => void;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value <= 0) return 0;
  return value >= 1 ? 1 : value;
}

function readSigned24LE(bytes: Uint8Array, offset: number): number {
  let v = bytes[offset] | (bytes[offset + 1] << 8) | (bytes[offset + 2] << 16);
  if (v & 0x800000) {
    v |= ~0xffffff;
  }
  return v;
}

export function isGzipBytes(bytes: Uint8Array): boolean {
  return bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b;
}

export async function gunzipBytes(bytes: Uint8Array): Promise<Uint8Array> {
  if (!isGzipBytes(bytes)) {
    return bytes;
  }
  if (typeof DecompressionStream !== 'function') {
    throw new Error('DecompressionStream unavailable for gzip .spz');
  }
  const ownedCopy = new Uint8Array(bytes.byteLength);
  ownedCopy.set(bytes);
  const stream = new Blob([ownedCopy]).stream().pipeThrough(new DecompressionStream('gzip'));
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (value) {
      total += value.byteLength;
      if (total > MAX_ROOM_SPLAT_BYTES * 4) {
        throw new Error('Decompressed .spz payload exceeds safety cap');
      }
      chunks.push(value);
    }
  }
  const merged = new Uint8Array(total);
  let pos = 0;
  for (const chunk of chunks) {
    merged.set(chunk, pos);
    pos += chunk.byteLength;
  }
  return merged;
}

/**
 * Decode raw (uncompressed) Niantic `.spz` v2/v3 bytes into centered positions, RGB colors,
 * and alpha values suitable for WebGL Gaussian backdrop rendering.
 */
export function parseSpzBytes(rawBytes: Uint8Array): ParsedSpzCloud {
  if (rawBytes.byteLength < 16) {
    throw new Error('SPZ buffer truncated (< 16-byte header)');
  }
  const view = new DataView(rawBytes.buffer, rawBytes.byteOffset, rawBytes.byteLength);
  const magic = view.getUint32(0, true);
  if (magic !== SPZ_MAGIC_LE) {
    throw new Error(`Invalid SPZ magic 0x${magic.toString(16)}`);
  }
  const version = view.getUint32(4, true);
  if (version === 4) {
    const header = parseSpzV4Header(rawBytes);
    throw new SpzFormatError(
      `SPZ v4 (${header.numPoints.toLocaleString()} points, ${header.numStreams} ZSTD streams, SH${header.shDegree}) is not supported by the pure-Three.js fallback decoder; install SparkJS or upload an SPZ v2/v3 file.`,
      'SPZ_V4_ZSTD_UNSUPPORTED',
      header
    );
  }
  if (version < 2 || version > 3) {
    throw new SpzFormatError(`Unsupported SPZ version ${version}`);
  }
  const numPoints = view.getUint32(8, true);
  if (numPoints === 0) {
    throw new Error('SPZ file contains 0 points');
  }
  if (numPoints > MAX_ROOM_POINTS) {
    throw new Error(`SPZ point count ${numPoints} exceeds room backdrop cap (${MAX_ROOM_POINTS})`);
  }
  const fractionalBits = rawBytes[13];
  const scale = 1 / Math.pow(2, fractionalBits);

  const posOffset = 16;
  const posBytes = numPoints * 9;
  const alphaOffset = posOffset + posBytes;
  const alphaBytes = numPoints;
  const colorOffset = alphaOffset + alphaBytes;
  const colorBytes = numPoints * 3;
  const minLength = colorOffset + colorBytes;
  if (rawBytes.byteLength < minLength) {
    throw new Error(
      `SPZ buffer truncated: need ${minLength} bytes for ${numPoints} points, got ${rawBytes.byteLength}`
    );
  }

  const positions = new Float32Array(numPoints * 3);
  const alphas = new Float32Array(numPoints);
  const colors = new Float32Array(numPoints * 3);

  let sumX = 0;
  let sumY = 0;
  let sumZ = 0;
  for (let i = 0; i < numPoints; i += 1) {
    const base = posOffset + i * 9;
    const x = readSigned24LE(rawBytes, base) * scale;
    const y = readSigned24LE(rawBytes, base + 3) * scale;
    const z = readSigned24LE(rawBytes, base + 6) * scale;
    positions[i * 3] = x;
    positions[i * 3 + 1] = y;
    positions[i * 3 + 2] = z;
    sumX += x;
    sumY += y;
    sumZ += z;

    alphas[i] = clamp01(rawBytes[alphaOffset + i] / 255);

    const cBase = colorOffset + i * 3;
    colors[i * 3] = clamp01(0.5 + (SH_C0 * ((rawBytes[cBase] / 255) - 0.5)) / SPZ_COLOR_SCALE);
    colors[i * 3 + 1] = clamp01(
      0.5 + (SH_C0 * ((rawBytes[cBase + 1] / 255) - 0.5)) / SPZ_COLOR_SCALE
    );
    colors[i * 3 + 2] = clamp01(
      0.5 + (SH_C0 * ((rawBytes[cBase + 2] / 255) - 0.5)) / SPZ_COLOR_SCALE
    );
  }

  const mx = sumX / numPoints;
  const my = sumY / numPoints;
  const mz = sumZ / numPoints;
  let maxDistSq = 0.01;
  for (let i = 0; i < numPoints; i += 1) {
    const dx = positions[i * 3] - mx;
    const dy = positions[i * 3 + 1] - my;
    const dz = positions[i * 3 + 2] - mz;
    positions[i * 3] = dx;
    positions[i * 3 + 1] = dy;
    positions[i * 3 + 2] = dz;
    const dSq = dx * dx + dy * dy + dz * dz;
    if (dSq > maxDistSq) maxDistSq = dSq;
  }

  return {
    version,
    pointCount: numPoints,
    positions,
    colors,
    alphas,
    radius: Math.sqrt(maxDistSq),
  };
}

/**
 * Extract an optional preview image URL from a PlayCanvas `.sog` JSON metadata file.
 * Rejects non-https/relative unsafe schemes (`javascript:`, `data:`).
 */
export function extractSogPreviewUrl(jsonBytes: Uint8Array, baseUrl: string): string | null {
  try {
    const text = new TextDecoder().decode(jsonBytes);
    if (!text.trimStart().startsWith('{')) {
      return null;
    }
    const parsed = JSON.parse(text) as Record<string, unknown>;
    const candidate =
      (typeof parsed.preview_url === 'string' && parsed.preview_url) ||
      (typeof parsed.thumbnail === 'string' && parsed.thumbnail) ||
      (typeof parsed.equirect_url === 'string' && parsed.equirect_url) ||
      null;
    if (!candidate) {
      return null;
    }
    const resolved = new URL(candidate, baseUrl);
    if (resolved.protocol !== 'https:' && resolved.protocol !== 'http:') {
      return null;
    }
    return resolved.href;
  } catch {
    return null;
  }
}

const ZIP_LOCAL_HEADER_SIG = 0x04034b50;
const SOG_PREVIEW_CANDIDATES = [
  'preview.webp',
  'thumbnail.webp',
  'preview.png',
  'thumbnail.png',
  'preview.jpg',
  'thumbnail.jpg',
  'means_l.webp',
];

function inferImageMime(filename: string): string {
  const lower = filename.toLowerCase();
  if (lower.endsWith('.png')) return 'image/png';
  if (lower.endsWith('.jpg') || lower.endsWith('.jpeg')) return 'image/jpeg';
  return 'image/webp';
}

export interface SogZipEntry {
  name: string;
  data: Uint8Array;
}

/**
 * Pure zero-dependency ZIP Local File Header reader for PlayCanvas `.sog` bundles.
 * Supports stored (method 0) and deflate-raw (method 8) entries with strict size caps.
 */
export async function extractSogZipPreview(
  zipBytes: Uint8Array
): Promise<{ filename: string; mimeType: string; bytes: Uint8Array } | null> {
  if (zipBytes.byteLength < 30) {
    return null;
  }
  const view = new DataView(zipBytes.buffer, zipBytes.byteOffset, zipBytes.byteLength);
  if (view.getUint32(0, true) !== ZIP_LOCAL_HEADER_SIG) {
    return null;
  }

  let offset = 0;
  let totalInflated = 0;
  let entriesRead = 0;
  const maxEntries = 64;
  const decoder = new TextDecoder();

  while (offset + 30 <= zipBytes.byteLength && entriesRead < maxEntries) {
    const sig = view.getUint32(offset, true);
    if (sig !== ZIP_LOCAL_HEADER_SIG) {
      break;
    }
    const method = view.getUint16(offset + 8, true);
    const compSize = view.getUint32(offset + 18, true);
    const uncompSize = view.getUint32(offset + 22, true);
    const nameLen = view.getUint16(offset + 26, true);
    const extraLen = view.getUint16(offset + 28, true);
    const nameStart = offset + 30;
    const dataStart = nameStart + nameLen + extraLen;
    if (dataStart > zipBytes.byteLength || compSize > zipBytes.byteLength - dataStart) {
      throw new Error('Corrupt or truncated .sog ZIP archive');
    }
    if (uncompSize > MAX_ROOM_SPLAT_BYTES) {
      throw new Error('Decompressed .sog entry exceeds safety cap');
    }
    const rawName = decoder.decode(zipBytes.subarray(nameStart, nameStart + nameLen));
    const baseName = rawName.split('/').pop()?.toLowerCase() ?? '';
    const compressed = zipBytes.subarray(dataStart, dataStart + compSize);
    offset = dataStart + compSize;
    entriesRead += 1;

    if (!SOG_PREVIEW_CANDIDATES.includes(baseName) || compressed.byteLength === 0) {
      continue;
    }

    let outBytes: Uint8Array;
    if (method === 0) {
      outBytes = compressed.slice();
    } else if (method === 8) {
      if (typeof DecompressionStream !== 'function') {
        return null;
      }
      const copy = new Uint8Array(compressed.byteLength);
      copy.set(compressed);
      const stream = new Blob([copy]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
      const reader = stream.getReader();
      const chunks: Uint8Array[] = [];
      let size = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) {
          size += value.byteLength;
          totalInflated += value.byteLength;
          if (size > MAX_ROOM_SPLAT_BYTES || totalInflated > MAX_ROOM_SPLAT_BYTES) {
            throw new Error('Decompressed .sog archive exceeds 25 MB cap');
          }
          chunks.push(value);
        }
      }
      outBytes = new Uint8Array(size);
      let pos = 0;
      for (const ch of chunks) {
        outBytes.set(ch, pos);
        pos += ch.byteLength;
      }
    } else {
      continue;
    }

    return {
      filename: baseName,
      mimeType: inferImageMime(baseName),
      bytes: outBytes,
    };
  }
  return null;
}

function isZipBytes(bytes: Uint8Array): boolean {
  return bytes.byteLength >= 4 && bytes[0] === 0x50 && bytes[1] === 0x4b;
}

function peekSpzVersion(rawBytes: Uint8Array): number | null {
  if (rawBytes.byteLength < 8) return null;
  const view = new DataView(rawBytes.buffer, rawBytes.byteOffset, rawBytes.byteLength);
  if (view.getUint32(0, true) !== SPZ_MAGIC_LE) return null;
  return view.getUint32(4, true);
}

async function mountWithSparkJs(
  host: HTMLElement,
  opts: {
    format: RoomFormat;
    bytes: Uint8Array;
    url: string;
    signal: AbortSignal;
    onReady?: (pointCount: number) => void;
    onError?: (reason: string) => void;
  }
): Promise<CustomRoomHandle | null> {
  const { format, bytes, url, signal, onReady, onError } = opts;
  const [THREE, spark] = await Promise.all([
    import('three'),
    import('@sparkjsdev/spark'),
  ]);
  if (signal.aborted) return null;

  const width = Math.max(1, host.clientWidth || window.innerWidth);
  const height = Math.max(1, host.clientHeight || window.innerHeight);

  const renderer = new THREE.WebGLRenderer({
    antialias: false,
    alpha: true,
    powerPreference: 'high-performance',
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(width, height, false);
  renderer.domElement.style.width = '100%';
  renderer.domElement.style.height = '100%';
  renderer.domElement.style.display = 'block';

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(48, width / height, 0.05, 100);
  const sparkRenderer = new spark.SparkRenderer({ renderer });
  scene.add(sparkRenderer);

  const ownedBytes = new Uint8Array(bytes.byteLength);
  ownedBytes.set(bytes);
  const fileType =
    format === 'sog'
      ? isZipBytes(ownedBytes)
        ? spark.SplatFileType.PCSOGSZIP
        : spark.SplatFileType.PCSOGS
      : spark.SplatFileType.SPZ;

  const splatMesh = new spark.SplatMesh({
    fileBytes: ownedBytes,
    fileType,
    fileName: url,
  });

  try {
    await splatMesh.initialized;
  } catch (err) {
    splatMesh.dispose();
    renderer.dispose();
    throw err;
  }
  if (signal.aborted) {
    splatMesh.dispose();
    renderer.dispose();
    return null;
  }

  scene.add(splatMesh);

  const box = splatMesh.getBoundingBox(true);
  const center = new THREE.Vector3();
  const size = new THREE.Vector3();
  if (!box.isEmpty()) {
    box.getCenter(center);
    box.getSize(size);
  }
  const radius = Math.max(0.6, size.length() * 0.5 || 1.2);
  const camDist = Math.max(1.2, radius * 1.45);
  camera.position.set(center.x, center.y, center.z + camDist);
  camera.lookAt(center);

  host.innerHTML = '';
  host.appendChild(renderer.domElement);

  const pointCount = splatMesh.packedSplats?.numSplats ?? 0;
  let pointerX = 0;
  let pointerY = 0;
  let reducedMotion = false;
  let disposed = false;
  let rafId = 0;

  const handleContextLost = (event: Event) => {
    event.preventDefault();
    if (!disposed) {
      onError?.('WebGL context lost in SparkJS 3DGS room backdrop');
    }
  };
  renderer.domElement.addEventListener('webglcontextlost', handleContextLost);

  const onResize = () => {
    if (disposed) return;
    const w = Math.max(1, host.clientWidth || window.innerWidth);
    const h = Math.max(1, host.clientHeight || window.innerHeight);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h, false);
  };
  window.addEventListener('resize', onResize);

  const renderLoop = () => {
    if (disposed) return;
    const targetX = center.x + (reducedMotion ? 0 : pointerX * radius * 0.16);
    const targetY = center.y + (reducedMotion ? 0 : -pointerY * radius * 0.1);
    camera.position.x += (targetX - camera.position.x) * 0.08;
    camera.position.y += (targetY - camera.position.y) * 0.08;
    camera.position.z = center.z + camDist;
    camera.lookAt(center);
    renderer.render(scene, camera);
    rafId = window.requestAnimationFrame(renderLoop);
  };
  renderLoop();
  onReady?.(pointCount);

  return {
    pointCount,
    setPointerOffset(x: number, y: number) {
      pointerX = Number.isFinite(x) ? Math.max(-1, Math.min(1, x)) : 0;
      pointerY = Number.isFinite(y) ? Math.max(-1, Math.min(1, y)) : 0;
    },
    setReducedMotion(reduced: boolean) {
      reducedMotion = reduced;
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', onResize);
      renderer.domElement.removeEventListener('webglcontextlost', handleContextLost);
      splatMesh.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement);
      }
    },
  };
}

export async function mountCustomRoomBackdrop(
  host: HTMLElement,
  opts: CustomRoomMountOptions
): Promise<CustomRoomHandle | null> {
  const { format, url, signal, onReady, onFallbackImage, onNotice, onError } = opts;
  try {
    const res = await fetch(url, { signal, mode: 'cors' });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} fetching custom room backdrop`);
    }
    const arrayBuf = await res.arrayBuffer();
    if (signal.aborted) return null;
    if (arrayBuf.byteLength > MAX_ROOM_SPLAT_BYTES) {
      throw new Error('Custom room backdrop exceeds 25 MB limit');
    }
    const bytes = new Uint8Array(arrayBuf);

    let preDecodedSpzRaw: Uint8Array | null = null;
    // Reject SPZ v4 (ZSTD multi-stream) explicitly before invoking Spark 0.1.10.
    if (format === 'spz') {
      const maybeRaw = await gunzipBytes(bytes);
      preDecodedSpzRaw = maybeRaw;
      if (signal.aborted) return null;
      if (peekSpzVersion(maybeRaw) === 4) {
        const header = parseSpzV4Header(maybeRaw);
        throw new SpzFormatError(
          `SPZ v4 (${header.numPoints.toLocaleString()} points, ${header.numStreams} ZSTD streams, SH${header.shDegree}) requires @sparkjsdev/spark 2.x (three >= 0.180.0); upload an SPZ v2/v3 or .sog file.`,
          'SPZ_V4_ZSTD_UNSUPPORTED',
          header
        );
      }
      // Prefer full sorted 3D Gaussian splatting via SparkJS on WebGL2.
      try {
        const sparkHandle = await mountWithSparkJs(host, {
          format,
          bytes,
          url,
          signal,
          onReady,
          onError,
        });
        if (sparkHandle || signal.aborted) {
          return sparkHandle;
        }
      } catch (sparkErr) {
        console.warn('[room-splat-loader] SparkJS mount failed, falling back to THREE.Points:', sparkErr);
      }
    }

    if (format === 'sog') {
      try {
        const sparkHandle = await mountWithSparkJs(host, {
          format,
          bytes,
          url,
          signal,
          onReady,
          onError,
        });
        if (sparkHandle || signal.aborted) {
          return sparkHandle;
        }
      } catch (sparkErr) {
        console.warn('[room-splat-loader] SparkJS .sog mount failed, falling back to 2D preview:', sparkErr);
      }
      const previewUrl = extractSogPreviewUrl(bytes, url);
      if (previewUrl) {
        const notice = 'Showing 2D preview image from .sog scene (SparkJS 3DGS renderer unavailable).';
        console.warn('[room-splat-loader]', notice);
        onNotice?.(notice);
        onFallbackImage?.(previewUrl);
        return null;
      }
      const zipPreview = await extractSogZipPreview(bytes);
      if (zipPreview && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
        const notice = 'Showing embedded 2D preview from .sog bundle (SparkJS 3DGS renderer unavailable).';
        console.warn('[room-splat-loader]', notice);
        onNotice?.(notice);
        const owned = new Uint8Array(zipPreview.bytes.byteLength);
        owned.set(zipPreview.bytes);
        const blobUrl = URL.createObjectURL(new Blob([owned], { type: zipPreview.mimeType }));
        onFallbackImage?.(blobUrl);
        return {
          pointCount: 0,
          notice,
          setPointerOffset() {},
          setReducedMotion() {},
          dispose() {
            URL.revokeObjectURL(blobUrl);
          },
        };
      }
      throw new Error('Binary .sog bundle contains no preview image; keeping studio fallback');
    }

    const rawBytes = preDecodedSpzRaw ?? (await gunzipBytes(bytes));
    if (signal.aborted) return null;
    const cloud = parseSpzBytes(rawBytes);

    const THREE = await import('three');
    if (signal.aborted) return null;

    const width = Math.max(1, host.clientWidth || window.innerWidth);
    const height = Math.max(1, host.clientHeight || window.innerHeight);

    const renderer = new THREE.WebGLRenderer({
      antialias: false,
      alpha: true,
      powerPreference: 'low-power',
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.style.display = 'block';
    host.innerHTML = '';
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, width / height, 0.05, 100);
    const camDist = Math.max(1.2, cloud.radius * 1.45);
    camera.position.set(0, 0, camDist);

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(cloud.positions, 3));
    geometry.setAttribute('color', new THREE.BufferAttribute(cloud.colors, 3));
    geometry.setAttribute('aAlpha', new THREE.BufferAttribute(cloud.alphas, 1));

    const material = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      uniforms: {
        uPointScale: { value: Math.max(18, Math.min(48, 30 * (cloud.radius || 1))) },
      },
      vertexShader: `
        attribute float aAlpha;
        varying vec3 vColor;
        varying float vAlpha;
        uniform float uPointScale;
        void main() {
          vColor = color;
          vAlpha = aAlpha;
          vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
          gl_Position = projectionMatrix * mvPosition;
          gl_PointSize = clamp(uPointScale / max(-mvPosition.z, 0.4), 1.5, 22.0);
        }
      `,
      fragmentShader: `
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          vec2 d = gl_PointCoord - vec2(0.5);
          float r2 = dot(d, d);
          if (r2 > 0.25) discard;
          float falloff = exp(-r2 * 14.0);
          gl_FragColor = vec4(vColor, vAlpha * falloff * 0.85);
        }
      `,
      vertexColors: true,
    });

    const points = new THREE.Points(geometry, material);
    scene.add(points);

    let pointerX = 0;
    let pointerY = 0;
    let reducedMotion = false;
    let disposed = false;
    let rafId = 0;

    const handleContextLost = (event: Event) => {
      event.preventDefault();
      if (!disposed) {
        onError?.('WebGL context lost in custom room backdrop');
      }
    };
    renderer.domElement.addEventListener('webglcontextlost', handleContextLost);

    const onResize = () => {
      if (disposed) return;
      const w = Math.max(1, host.clientWidth || window.innerWidth);
      const h = Math.max(1, host.clientHeight || window.innerHeight);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    window.addEventListener('resize', onResize);

    const renderLoop = () => {
      if (disposed) return;
      const targetX = reducedMotion ? 0 : pointerX * cloud.radius * 0.16;
      const targetY = reducedMotion ? 0 : -pointerY * cloud.radius * 0.1;
      camera.position.x += (targetX - camera.position.x) * 0.08;
      camera.position.y += (targetY - camera.position.y) * 0.08;
      camera.position.z = camDist;
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
      rafId = window.requestAnimationFrame(renderLoop);
    };
    renderLoop();
    const fallbackNotice =
      'Rendering unsorted THREE.Points preview instead of full SparkJS 3D Gaussian splats.';
    console.warn('[room-splat-loader]', fallbackNotice);
    onNotice?.(fallbackNotice);
    onReady?.(cloud.pointCount);

    return {
      pointCount: cloud.pointCount,
      notice: fallbackNotice,
      setPointerOffset(x: number, y: number) {
        pointerX = Number.isFinite(x) ? Math.max(-1, Math.min(1, x)) : 0;
        pointerY = Number.isFinite(y) ? Math.max(-1, Math.min(1, y)) : 0;
      },
      setReducedMotion(reduced: boolean) {
        reducedMotion = reduced;
      },
      dispose() {
        if (disposed) return;
        disposed = true;
        window.cancelAnimationFrame(rafId);
        window.removeEventListener('resize', onResize);
        renderer.domElement.removeEventListener('webglcontextlost', handleContextLost);
        geometry.dispose();
        material.dispose();
        renderer.dispose();
        if (renderer.domElement.parentNode === host) {
          host.removeChild(renderer.domElement);
        }
      },
    };
  } catch (err) {
    if (!signal.aborted) {
      onError?.(err instanceof Error ? err.message : 'Failed to load custom room backdrop');
    }
    return null;
  }
}
