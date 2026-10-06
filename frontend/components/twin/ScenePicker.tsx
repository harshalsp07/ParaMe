'use client';

import React from 'react';
import { Volume2, VolumeX } from 'lucide-react';
import { SCENES, type SceneId } from '@/lib/twin/scenes';
import { cn } from '@/lib/utils';

export interface ScenePickerProps {
  activeSceneId: SceneId;
  onSelect: (sceneId: SceneId) => void;
  ambienceEnabled?: boolean;
  onToggleAmbience?: () => void;
  className?: string;
}

export function ScenePicker({
  activeSceneId,
  onSelect,
  ambienceEnabled = false,
  onToggleAmbience,
  className,
}: ScenePickerProps) {
  return (
    <div
      className={cn(
        'inline-flex flex-wrap items-center gap-1 rounded-full border border-hairline bg-[color-mix(in_srgb,var(--bg-chassis)_84%,transparent)] p-1 backdrop-blur-md',
        className
      )}
      role="group"
      aria-label="Studio background scene"
    >
      {SCENES.map((scene) => {
        const active = scene.id === activeSceneId;
        return (
          <button
            key={scene.id}
            type="button"
            title={scene.description}
            aria-pressed={active}
            onClick={() => onSelect(scene.id)}
            className={cn(
              'rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors duration-150 ease-detent',
              active
                ? 'border border-strong bg-raised text-ink-primary'
                : 'border border-transparent text-ink-muted hover:text-ink-primary'
            )}
          >
            {scene.label}
          </button>
        );
      })}
      {onToggleAmbience && (
        <>
          <span aria-hidden="true" className="mx-0.5 h-3.5 w-px bg-border-hairline" />
          <button
            type="button"
            aria-pressed={ambienceEnabled}
            aria-label={ambienceEnabled ? 'Mute room ambience' : 'Play room ambience'}
            title={ambienceEnabled ? 'Room ambience on' : 'Room ambience off'}
            onClick={onToggleAmbience}
            className={cn(
              'inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors duration-150 ease-detent',
              ambienceEnabled
                ? 'border border-signal bg-signal-wash text-signal'
                : 'border border-transparent text-ink-muted hover:text-ink-primary'
            )}
          >
            {ambienceEnabled ? (
              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span className="hidden sm:inline">Ambience</span>
          </button>
        </>
      )}
    </div>
  );
}
