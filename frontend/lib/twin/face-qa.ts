/**
 * Client-side Face QA using lazy-imported `@mediapipe/tasks-vision@1.5.0` Face Landmarker.
 * Never top-level statically imports MediaPipe so it stays out of shared bundles.
 */

export const FACE_QA_THRESHOLDS = {
  maxAngleDeg: 10,
  minSharpness: 80,
  minExposure: 70,
  maxExposure: 210,
  minEyeOpenness: 0.45,
} as const;

export const MEDIAPIPE_WASM_URL =
  (typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_MEDIAPIPE_WASM_URL) ||
  'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/wasm';

export const FACE_LANDMARKER_MODEL_URL =
  (typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_FACE_LANDMARKER_MODEL_URL) ||
  'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task';

export interface FaceCropBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface FaceQaChecks {
  singleFace: boolean;
  yawDeg: number;
  pitchDeg: number;
  rollDeg: number;
  sharpness: number;
  exposure: number;
  eyeOpenness: number;
}

export interface FaceQaResult {
  ok: boolean;
  checks: FaceQaChecks;
  warnings: string[];
  crop?: FaceCropBox;
  landmarks?: Array<{ x: number; y: number }>;
}

export interface EvaluateFaceQaInput {
  faceCount: number;
  yawDeg: number;
  pitchDeg: number;
  rollDeg: number;
  sharpness: number;
  exposure: number;
  eyeOpenness: number;
  crop?: FaceCropBox;
  landmarks?: Array<{ x: number; y: number }>;
}

interface MinimalLandmarkResult {
  faceLandmarks: Array<Array<{ x: number; y: number; z: number }>>;
  facialTransformationMatrixes?: Array<{ rows: number; columns: number; data: ArrayLike<number> }>;
  faceBlendshapes?: Array<{ categories: Array<{ categoryName: string; score: number }> }>;
}

export interface FaceLandmarkerLike {
  detect(image: unknown): MinimalLandmarkResult;
  detectForVideo?(videoFrame: unknown, timestamp: number): MinimalLandmarkResult;
  close(): void;
}

export interface FaceQaOptions {
  /** Pre-extracted ImageData used for blur & exposure calculation (also useful for testing). */
  imageData?: ImageData;
  /** Optional injected landmarker instance (also useful for testing). */
  landmarker?: FaceLandmarkerLike;
}

function lumaAt(data: Uint8ClampedArray, idx: number): number {
  return 0.2126 * data[idx] + 0.7152 * data[idx + 1] + 0.0722 * data[idx + 2];
}

function clampCrop(imageData: ImageData, crop?: FaceCropBox): FaceCropBox {
  const { width, height } = imageData;
  if (!crop) {
    return { x: 0, y: 0, width, height };
  }
  const x = Math.max(0, Math.min(width - 1, Math.floor(crop.x)));
  const y = Math.max(0, Math.min(height - 1, Math.floor(crop.y)));
  const w = Math.max(1, Math.min(width - x, Math.floor(crop.width)));
  const h = Math.max(1, Math.min(height - y, Math.floor(crop.height)));
  return { x, y, width: w, height: h };
}

/**
 * Mean Rec.709 luminance in [0, 255] over the full image or face crop.
 */
export function computeMeanLuma(imageData: ImageData, crop?: FaceCropBox): number {
  const { width, data } = imageData;
  const box = clampCrop(imageData, crop);
  if (box.width <= 0 || box.height <= 0) {
    return 0;
  }
  let sum = 0;
  let count = 0;
  for (let y = box.y; y < box.y + box.height; y++) {
    const rowOffset = y * width;
    for (let x = box.x; x < box.x + box.width; x++) {
      sum += lumaAt(data, (rowOffset + x) * 4);
      count += 1;
    }
  }
  return count > 0 ? Number((sum / count).toFixed(2)) : 0;
}

/**
 * Variance of the 4-neighbor discrete Laplacian over grayscale luminance in the face crop.
 * Higher values indicate crisper edges / less motion or focus blur.
 */
export function computeLaplacianVariance(imageData: ImageData, crop?: FaceCropBox): number {
  const { width, data } = imageData;
  const box = clampCrop(imageData, crop);
  if (box.width < 3 || box.height < 3) {
    return 0;
  }

  let mean = 0;
  let m2 = 0;
  let n = 0;

  for (let y = box.y + 1; y < box.y + box.height - 1; y++) {
    const rowOffset = y * width;
    for (let x = box.x + 1; x < box.x + box.width - 1; x++) {
      const center = lumaAt(data, (rowOffset + x) * 4);
      const top = lumaAt(data, (rowOffset - width + x) * 4);
      const bottom = lumaAt(data, (rowOffset + width + x) * 4);
      const left = lumaAt(data, (rowOffset + x - 1) * 4);
      const right = lumaAt(data, (rowOffset + x + 1) * 4);
      const lap = top + bottom + left + right - 4 * center;

      n += 1;
      const delta = lap - mean;
      mean += delta / n;
      m2 += delta * (lap - mean);
    }
  }

  if (n < 2) {
    return 0;
  }
  return Number((m2 / n).toFixed(2));
}

/**
 * Extracts yaw, pitch, roll (degrees) from a column-major 4x4 MediaPipe facial transformation matrix.
 * Convention: R = Rz(roll) * Ry(yaw) * Rx(pitch).
 */
export function extractHeadPoseDeg(matrixData: ArrayLike<number>): {
  yawDeg: number;
  pitchDeg: number;
  rollDeg: number;
} {
  if (!matrixData || matrixData.length < 11) {
    return { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
  }
  // Column-major indices: r[row][col] = data[col * 4 + row]
  const r00 = matrixData[0];
  const r10 = matrixData[1];
  const r20 = matrixData[2];
  const r21 = matrixData[6];
  const r22 = matrixData[10];

  const sy = Math.max(-1, Math.min(1, -r20));
  const yawRad = Math.asin(sy);
  const cosYaw = Math.cos(yawRad);

  let pitchRad = 0;
  let rollRad = 0;
  if (Math.abs(cosYaw) > 1e-4) {
    pitchRad = Math.atan2(r21, r22);
    rollRad = Math.atan2(r10, r00);
  } else {
    rollRad = Math.atan2(-matrixData[4], matrixData[5]);
  }

  const radToDeg = 180 / Math.PI;
  return {
    yawDeg: Number((yawRad * radToDeg).toFixed(2)),
    pitchDeg: Number((pitchRad * radToDeg).toFixed(2)),
    rollDeg: Number((rollRad * radToDeg).toFixed(2)),
  };
}

/**
 * Computes normalized bounding box crop (in pixel coords) from MediaPipe face landmarks with small padding.
 */
function landmarkCropBox(
  landmarks: Array<{ x: number; y: number }>,
  width: number,
  height: number
): FaceCropBox {
  let minX = 1;
  let minY = 1;
  let maxX = 0;
  let maxY = 0;
  for (const pt of landmarks) {
    if (pt.x < minX) minX = pt.x;
    if (pt.y < minY) minY = pt.y;
    if (pt.x > maxX) maxX = pt.x;
    if (pt.y > maxY) maxY = pt.y;
  }
  const padX = (maxX - minX) * 0.1;
  const padY = (maxY - minY) * 0.1;
  const x = Math.max(0, Math.floor((minX - padX) * width));
  const y = Math.max(0, Math.floor((minY - padY) * height));
  const x2 = Math.min(width, Math.ceil((maxX + padX) * width));
  const y2 = Math.min(height, Math.ceil((maxY + padY) * height));
  return {
    x,
    y,
    width: Math.max(1, x2 - x),
    height: Math.max(1, y2 - y),
  };
}

function extractEyeOpenness(
  blendshapes?: Array<{ categories: Array<{ categoryName: string; score: number }> }>
): number {
  const categories = blendshapes?.[0]?.categories;
  if (!categories || categories.length === 0) {
    return 1;
  }
  let blinkLeft = 0;
  let blinkRight = 0;
  for (const cat of categories) {
    if (cat.categoryName === 'eyeBlinkLeft') blinkLeft = cat.score;
    if (cat.categoryName === 'eyeBlinkRight') blinkRight = cat.score;
  }
  const maxBlink = Math.max(blinkLeft, blinkRight);
  return Number(Math.max(0, Math.min(1, 1 - maxBlink)).toFixed(3));
}

/**
 * Pure threshold evaluator for Face Studio QA.
 * All 6 primary checks (`singleFace`, `|yaw|<10`, `|pitch|<10`, `|roll|<10`, `sharpness>=80`, `exposure in [70,210]`)
 * plus eye openness must pass for `ok: true`.
 */
export function evaluateFaceQa(input: EvaluateFaceQaInput): FaceQaResult {
  const singleFace = input.faceCount === 1;
  const warnings: string[] = [];

  if (input.faceCount === 0) {
    warnings.push('No face detected. Center your face inside the reticle.');
  } else if (input.faceCount > 1) {
    warnings.push('Multiple faces detected. Keep only one face in frame.');
  }

  if (singleFace) {
    if (Math.abs(input.yawDeg) >= FACE_QA_THRESHOLDS.maxAngleDeg) {
      warnings.push(
        `Head turned (yaw ${input.yawDeg.toFixed(1)}°). Look straight at the camera (< ±10°).`
      );
    }
    if (Math.abs(input.pitchDeg) >= FACE_QA_THRESHOLDS.maxAngleDeg) {
      warnings.push(
        `Head tilted vertically (pitch ${input.pitchDeg.toFixed(1)}°). Keep level (< ±10°).`
      );
    }
    if (Math.abs(input.rollDeg) >= FACE_QA_THRESHOLDS.maxAngleDeg) {
      warnings.push(
        `Head tilted sideways (roll ${input.rollDeg.toFixed(1)}°). Keep level (< ±10°).`
      );
    }
    if (input.sharpness < FACE_QA_THRESHOLDS.minSharpness) {
      warnings.push(
        `Image is too blurry (sharpness ${input.sharpness.toFixed(0)} < ${FACE_QA_THRESHOLDS.minSharpness}). Hold steady or improve focus.`
      );
    }
    if (input.exposure < FACE_QA_THRESHOLDS.minExposure) {
      warnings.push(
        `Lighting is too dark (exposure ${input.exposure.toFixed(0)} < ${FACE_QA_THRESHOLDS.minExposure}). Move toward a front light.`
      );
    } else if (input.exposure > FACE_QA_THRESHOLDS.maxExposure) {
      warnings.push(
        `Lighting is too bright / overexposed (exposure ${input.exposure.toFixed(0)} > ${FACE_QA_THRESHOLDS.maxExposure}). Reduce glare.`
      );
    }
    if (input.eyeOpenness < FACE_QA_THRESHOLDS.minEyeOpenness) {
      warnings.push('Eyes appear closed. Keep both eyes open and relaxed.');
    }
  }

  return {
    ok: singleFace && warnings.length === 0,
    checks: {
      singleFace,
      yawDeg: Number(input.yawDeg.toFixed(2)),
      pitchDeg: Number(input.pitchDeg.toFixed(2)),
      rollDeg: Number(input.rollDeg.toFixed(2)),
      sharpness: Number(input.sharpness.toFixed(2)),
      exposure: Number(input.exposure.toFixed(2)),
      eyeOpenness: Number(input.eyeOpenness.toFixed(3)),
    },
    warnings,
    ...(input.crop ? { crop: input.crop } : {}),
    ...(input.landmarks ? { landmarks: input.landmarks } : {}),
  };
}

let cachedImageLandmarkerPromise: Promise<FaceLandmarkerLike> | null = null;
let cachedVideoLandmarkerPromise: Promise<FaceLandmarkerLike> | null = null;

async function createLandmarker(runningMode: 'IMAGE' | 'VIDEO'): Promise<FaceLandmarkerLike> {
  // Strictly lazy-imported so @mediapipe/tasks-vision is only loaded on /dashboard/face.
  const vision = await import('@mediapipe/tasks-vision');
  const fileset = await vision.FilesetResolver.forVisionTasks(MEDIAPIPE_WASM_URL);
  return await vision.FaceLandmarker.createFromOptions(fileset, {
    baseOptions: {
      modelAssetPath: FACE_LANDMARKER_MODEL_URL,
      delegate: 'GPU',
    },
    runningMode,
    numFaces: 2,
    minFaceDetectionConfidence: 0.5,
    minFacePresenceConfidence: 0.5,
    minTrackingConfidence: 0.5,
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: true,
  });
}

function getLandmarker(runningMode: 'IMAGE' | 'VIDEO'): Promise<FaceLandmarkerLike> {
  if (runningMode === 'VIDEO') {
    if (!cachedVideoLandmarkerPromise) {
      cachedVideoLandmarkerPromise = createLandmarker('VIDEO').catch((err) => {
        cachedVideoLandmarkerPromise = null;
        throw err;
      });
    }
    return cachedVideoLandmarkerPromise;
  }
  if (!cachedImageLandmarkerPromise) {
    cachedImageLandmarkerPromise = createLandmarker('IMAGE').catch((err) => {
      cachedImageLandmarkerPromise = null;
      throw err;
    });
  }
  return cachedImageLandmarkerPromise;
}

function extractImageDataFromSource(
  source: HTMLImageElement | HTMLCanvasElement | HTMLVideoElement | ImageBitmap
): ImageData {
  const width =
    'videoWidth' in source && source.videoWidth > 0
      ? source.videoWidth
      : 'naturalWidth' in source && source.naturalWidth > 0
        ? source.naturalWidth
        : source.width;
  const height =
    'videoHeight' in source && source.videoHeight > 0
      ? source.videoHeight
      : 'naturalHeight' in source && source.naturalHeight > 0
        ? source.naturalHeight
        : source.height;

  const targetMax = 640;
  const scale = Math.min(1, targetMax / Math.max(width, height, 1));
  const w = Math.max(1, Math.round(width * scale));
  const h = Math.max(1, Math.round(height * scale));

  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    throw new Error('Could not acquire 2D canvas context for face QA.');
  }
  ctx.drawImage(source as CanvasImageSource, 0, 0, w, h);
  return ctx.getImageData(0, 0, w, h);
}

function scoreDetectionResult(result: MinimalLandmarkResult, imageData: ImageData): FaceQaResult {
  const faceCount = result.faceLandmarks?.length ?? 0;
  if (faceCount !== 1) {
    const exposure = computeMeanLuma(imageData);
    const sharpness = computeLaplacianVariance(imageData);
    return evaluateFaceQa({
      faceCount,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      sharpness,
      exposure,
      eyeOpenness: 0,
    });
  }

  const landmarks = result.faceLandmarks[0];
  const crop = landmarkCropBox(landmarks, imageData.width, imageData.height);
  const sharpness = computeLaplacianVariance(imageData, crop);
  const exposure = computeMeanLuma(imageData, crop);
  const matrixData = result.facialTransformationMatrixes?.[0]?.data;
  const pose = matrixData
    ? extractHeadPoseDeg(matrixData)
    : { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
  const eyeOpenness = extractEyeOpenness(result.faceBlendshapes);

  return evaluateFaceQa({
    faceCount: 1,
    yawDeg: pose.yawDeg,
    pitchDeg: pose.pitchDeg,
    rollDeg: pose.rollDeg,
    sharpness,
    exposure,
    eyeOpenness,
    crop,
    landmarks: landmarks.map((pt) => ({ x: pt.x, y: pt.y })),
  });
}

/**
 * Runs MediaPipe Face Landmarker + Laplacian blur + mean luma check on a still image.
 */
export async function analyzeFaceImage(
  source: HTMLImageElement | HTMLCanvasElement | ImageBitmap | ImageData,
  options: FaceQaOptions = {}
): Promise<FaceQaResult> {
  const imageData =
    options.imageData ??
    (typeof ImageData !== 'undefined' && source instanceof ImageData
      ? source
      : 'data' in source && 'width' in source && 'height' in source
        ? (source as ImageData)
        : extractImageDataFromSource(source as HTMLImageElement | HTMLCanvasElement | ImageBitmap));

  const landmarker = options.landmarker ?? (await getLandmarker('IMAGE'));
  const result = landmarker.detect(source);
  return scoreDetectionResult(result, imageData);
}

/**
 * Runs MediaPipe Face Landmarker in VIDEO mode on a live webcam frame.
 */
export async function analyzeVideoFrame(
  video: HTMLVideoElement,
  timestampMs: number,
  options: FaceQaOptions = {}
): Promise<FaceQaResult> {
  const imageData = options.imageData ?? extractImageDataFromSource(video);
  const landmarker = options.landmarker ?? (await getLandmarker('VIDEO'));
  const result = landmarker.detectForVideo
    ? landmarker.detectForVideo(video, timestampMs)
    : landmarker.detect(video);
  return scoreDetectionResult(result, imageData);
}

/**
 * Releases cached Face Landmarker WASM/GPU instances.
 */
export function disposeFaceLandmarker(): void {
  const imageP = cachedImageLandmarkerPromise;
  const videoP = cachedVideoLandmarkerPromise;
  cachedImageLandmarkerPromise = null;
  cachedVideoLandmarkerPromise = null;

  if (imageP) {
    void imageP.then((lm) => lm.close()).catch(() => undefined);
  }
  if (videoP) {
    void videoP.then((lm) => lm.close()).catch(() => undefined);
  }
}

export function __resetFaceLandmarkerForTests(): void {
  disposeFaceLandmarker();
}
