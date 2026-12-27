/**
 * Compact 59-byte quantized ARKit-52 + head YXZ frame codec for LiveKit `twin.puppet` takeover.
 * Strict security gate: visitor stages MUST reject puppet frames unless sender identity
 * carries the server-minted `owner:` prefix.
 */

export const PUPPET_FRAME_BYTES = 59;
export const PUPPET_TOPIC = 'twin.puppet';

export interface PuppetFrame {
  blendshapes: Float32Array; // 52 values in [0, 1]
  headYxzRad: [number, number, number];
  timestampMs: number;
}

export function isAuthorizedPuppetSender(participantIdentity: string | null | undefined): boolean {
  if (!participantIdentity) return false;
  return participantIdentity.startsWith('owner:');
}

export function encodePuppetFrame(frame: PuppetFrame): Uint8Array {
  const buf = new Uint8Array(PUPPET_FRAME_BYTES);
  const view = new DataView(buf.buffer);
  for (let i = 0; i < 52; i += 1) {
    const v = frame.blendshapes[i] ?? 0;
    const clamped = Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 0;
    buf[i] = Math.round(clamped * 255);
  }
  for (let j = 0; j < 3; j += 1) {
    const r = frame.headYxzRad[j] ?? 0;
    const clamped = Number.isFinite(r) ? Math.max(-Math.PI / 2, Math.min(Math.PI / 2, r)) : 0;
    view.setInt16(52 + j * 2, Math.round((clamped / (Math.PI / 2)) * 32767), true);
  }
  buf[58] = Math.floor(frame.timestampMs) & 0xff;
  return buf;
}

export function decodePuppetFrame(bytes: Uint8Array): PuppetFrame | null {
  if (bytes.byteLength !== PUPPET_FRAME_BYTES) {
    return null;
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const blendshapes = new Float32Array(52);
  for (let i = 0; i < 52; i += 1) {
    blendshapes[i] = bytes[i] / 255;
  }
  const headYxzRad: [number, number, number] = [
    (view.getInt16(52, true) / 32767) * (Math.PI / 2),
    (view.getInt16(54, true) / 32767) * (Math.PI / 2),
    (view.getInt16(56, true) / 32767) * (Math.PI / 2),
  ];
  return {
    blendshapes,
    headYxzRad,
    timestampMs: bytes[58],
  };
}
