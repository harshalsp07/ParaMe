/**
 * Bone/slot anchoring transforms for TRELLIS.2-4B `.glb` and CC0 starter props/wearables.
 */

export type AttachSlot = 'head_eyes' | 'head_top' | 'hand_right' | 'hand_left' | 'room_floor';

export interface AnchorTransform {
  position: readonly [number, number, number];
  rotationEulerRad: readonly [number, number, number];
  scale: number;
}

export const DEFAULT_SLOT_TRANSFORMS: Readonly<Record<AttachSlot, AnchorTransform>> = {
  head_eyes: { position: [0, 0.04, 0.11], rotationEulerRad: [0, 0, 0], scale: 0.18 },
  head_top: { position: [0, 0.16, 0.0], rotationEulerRad: [0, 0, 0], scale: 0.24 },
  hand_right: { position: [0.06, -0.02, 0.04], rotationEulerRad: [0, 0.4, 0], scale: 0.16 },
  hand_left: { position: [-0.06, -0.02, 0.04], rotationEulerRad: [0, -0.4, 0], scale: 0.16 },
  room_floor: { position: [0, -0.85, -1.2], rotationEulerRad: [0, 0, 0], scale: 1.0 },
} as const;

export function resolveAnchorTransform(
  slot: string | null | undefined,
  override?: Partial<AnchorTransform>
): AnchorTransform {
  const base =
    slot && slot in DEFAULT_SLOT_TRANSFORMS
      ? DEFAULT_SLOT_TRANSFORMS[slot as AttachSlot]
      : DEFAULT_SLOT_TRANSFORMS.room_floor;
  return {
    position: override?.position ?? base.position,
    rotationEulerRad: override?.rotationEulerRad ?? base.rotationEulerRad,
    scale:
      typeof override?.scale === 'number' && Number.isFinite(override.scale) && override.scale > 0
        ? Math.min(5, Math.max(0.05, override.scale))
        : base.scale,
  };
}
