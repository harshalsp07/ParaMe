'use client';

import * as React from 'react';
import { SCENES, type SceneId } from '@/lib/twin/scenes';
import type { ModeName } from '@/components/twin/TwinStage';
import { cn } from '@/lib/utils';

export type HeroMoodOption = {
  id: string;
  label: string;
  mode: ModeName;
  mood: string;
  intensity: number;
};

export const HERO_MOODS: readonly HeroMoodOption[] = [
  { id: 'neutral', label: 'Neutral', mode: 'idle', mood: 'neutral', intensity: 0.4 },
  { id: 'warm', label: 'Warm', mode: 'idle', mood: 'happy', intensity: 0.7 },
  { id: 'listening', label: 'Listening', mode: 'listening', mood: 'curious', intensity: 0.65 },
  { id: 'thinking', label: 'Thinking', mode: 'thinking', mood: 'thoughtful', intensity: 0.75 },
] as const;

export interface InteractiveStageControlsProps {
  sceneId: SceneId;
  moodId: string;
  onSelectScene: (id: SceneId) => void;
  onSelectMood: (option: HeroMoodOption) => void;
  className?: string;
}

export function InteractiveStageControls({
  sceneId,
  moodId,
  onSelectScene,
  onSelectMood,
  className,
}: InteractiveStageControlsProps) {
  return (
    <div
      className={cn(
        'space-y-3 rounded-[var(--radius-card)] border border-hairline bg-chassis p-3',
        className
      )}
    >
      <div className="space-y-1.5">
        <span className="caliper-label block">Backdrop</span>
        <div className="grid grid-cols-2 gap-1.5">
          {SCENES.map((scene) => {
            const active = scene.id === sceneId;
            return (
              <button
                key={scene.id}
                type="button"
                aria-pressed={active}
                onClick={() => onSelectScene(scene.id)}
                className={cn(
                  'group flex items-center gap-2 rounded-[var(--radius-badge)] border px-2 py-1.5 text-left transition-colors duration-150 ease-detent',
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
                  width={20}
                  height={20}
                  className="h-5 w-5 shrink-0 rounded-[3px] object-cover border border-hairline"
                />
                <span className="truncate text-[11px] font-medium">{scene.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2.5">
        <span className="caliper-label">Expression</span>
        <div className="flex flex-wrap gap-1.5">
          {HERO_MOODS.map((option) => {
            const active = option.id === moodId;
            return (
              <button
                key={option.id}
                type="button"
                aria-pressed={active}
                onClick={() => onSelectMood(option)}
                className={cn(
                  'rounded-[var(--radius-badge)] border px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.06em] transition-colors duration-150 ease-detent',
                  active
                    ? 'border-signal bg-signal text-signal-ink font-semibold'
                    : 'border-hairline bg-well text-ink-secondary hover:border-strong hover:text-ink-primary'
                )}
              >
                {option.label}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
