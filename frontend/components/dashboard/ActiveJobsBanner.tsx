'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { Loader2, ArrowRight } from 'lucide-react';
import { useAuth } from '@/lib/auth-client';
import { api, type JobStatusRecord } from '@/lib/api';

function routeForJobType(type: string): string {
  if (type === 'build_face') return '/dashboard/face';
  if (type === 'train_voice') return '/dashboard/voice';
  if (type === 'sing') return '/dashboard/songs';
  return '/dashboard';
}

function labelForJobType(type: string): string {
  if (type === 'build_face') return '3D Face Build';
  if (type === 'train_voice') return 'Voice Training';
  if (type === 'sing') return 'Song Generation';
  return 'GPU Job';
}

export interface ActiveJobsBannerProps {
  handle: string;
}

export function ActiveJobsBanner({ handle }: ActiveJobsBannerProps) {
  const { getToken } = useAuth();
  const [jobs, setJobs] = useState<JobStatusRecord[]>([]);

  useEffect(() => {
    if (!handle) return;
    let cancelled = false;

    const load = async () => {
      const token = await getToken();
      if (!token || cancelled) return;
      const res = await api.jobs.listActive(handle, token);
      if (!cancelled && res.data) {
        setJobs(res.data.jobs);
      }
    };

    void load();
    const timer = window.setInterval(() => void load(), 10_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [handle, getToken]);

  if (jobs.length === 0) {
    return null;
  }

  return (
    <div
      role="status"
      className="space-y-2 rounded-[var(--radius-card)] border border-signal bg-signal-wash px-4 py-3"
    >
      {jobs.map((job) => (
        <div
          key={job.id}
          className="flex flex-wrap items-center justify-between gap-3 text-xs"
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-signal" aria-hidden="true" />
            <span className="font-semibold text-ink-primary">
              {labelForJobType(job.type)}
            </span>
            <span className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-secondary">
              {job.stage || job.status} · {Math.round((job.progress || 0) * 100)}%
            </span>
          </div>
          <Link
            href={routeForJobType(job.type)}
            className="inline-flex items-center gap-1 font-medium text-signal hover:underline"
          >
            <span>Open studio</span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      ))}
    </div>
  );
}
