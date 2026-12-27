'use client';

import React from 'react';
import { Box, Volume2, VolumeX } from 'lucide-react';
import type { RoomBackdropMetadata } from '@/lib/api';
import { SCENES, type SceneId } from '@/lib/twin/scenes';
import { cn } from '@/lib/utils';

export interface ScenePickerProps {
  activeSceneId: SceneId;
  onSelect: (sceneId: SceneId) => void;
  customRoom?: RoomBackdropMetadata | null;
  customRoomActive?: boolean;
  onSelectCustomRoom?: () => void;
  ambienceEnabled?: boolean;
  onToggleAmbience?: () => void;
  className?: string;
}

export function ScenePicker({
  activeSceneId,
  onSelect,
  customRoom = null,
  customRoomActive = false,
  onSelectCustomRoom,
  ambienceEnabled = false,
  onToggleAmbience,
  className,
}: ScenePickerProps) {
  return (
    <div
      className={cn(
        'flex w-full min-w-[248px] flex-col gap-2 rounded-[var(--radius-card)] border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_92%,transparent)] p-2 backdrop-blur-md',
        className
      )}
      role="group"
      aria-label="Studio background scene"
    >
      {customRoom && customRoom.splat_url && onSelectCustomRoom && (
        <button
          type="button"
          aria-pressed={customRoomActive}
          onClick={onSelectCustomRoom}
          className={cn(
            'flex w-full items-center justify-between gap-2 rounded-[var(--radius-control)] border px-2.5 py-2 text-left transition-colors duration-150 ease-detent',
            customRoomActive
              ? 'border-signal bg-signal-wash text-ink-primary'
              : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
          )}
        >
          <span className="inline-flex min-w-0 items-center gap-2">
            <Box className="h-3.5 w-3.5 shrink-0 text-signal" aria-hidden="true" />
            <span className="truncate text-[11px] font-medium">{customRoom.name}</span>
          </span>
          <span className="shrink-0 rounded-badge border border-hairline bg-chassis px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.06em] text-ink-muted">
            .{customRoom.format}
          </span>
        </button>
      )}
      <div className="grid grid-cols-2 gap-1.5">
        {SCENES.map((scene) => {
          const active = !customRoomActive && scene.id === activeSceneId;
          return (
            <button
              key={scene.id}
              type="button"
              title={scene.description}
              aria-pressed={active}
              onClick={() => onSelect(scene.id)}
              className={cn(
                'group flex items-center gap-2 rounded-[var(--radius-control)] border p-1.5 text-left transition-colors duration-150 ease-detent',
                active
                  ? 'border-signal bg-signal-wash text-ink-primary'
                  : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
              )}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={scene.backdropImageUrl}
                alt=""
                aria-hidden="true"
                className="h-7 w-7 shrink-0 rounded-[6px] border border-hairline object-cover"
              />
              <span className="truncate text-[11px] font-medium leading-tight">
                {scene.label}
              </span>
            </button>
          );
        })}
      </div>

      {onToggleAmbience && (
        <button
          type="button"
          aria-pressed={ambienceEnabled}
          aria-label={ambienceEnabled ? 'Mute room ambience' : 'Play room ambience'}
          title={ambienceEnabled ? 'Room ambience on' : 'Room ambience off'}
          onClick={onToggleAmbience}
          className={cn(
            'flex w-full items-center justify-between rounded-[var(--radius-control)] border px-3 py-2 text-[11px] font-medium transition-colors duration-150 ease-detent',
            ambienceEnabled
              ? 'border-signal bg-signal-wash text-signal'
              : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
          )}
        >
          <span className="inline-flex items-center gap-2">
            {ambienceEnabled ? (
              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>Ambience audio</span>
          </span>
          <span className="font-mono text-[10px] uppercase tracking-[0.06em]">
            {ambienceEnabled ? 'ON' : 'OFF'}
          </span>
        </button>
      )}
    </div>
  );
}
