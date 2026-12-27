import { DualTwinStage } from '@/components/twin/DualTwinStage';

export const dynamic = 'force-dynamic';

interface StagePageProps {
  params: Promise<{ stageId: string }>;
}

export default async function StagePage({ params }: StagePageProps) {
  const { stageId } = await params;
  const apiBase = (process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_URL || '').replace(/\/$/, '');
  let stage: {
    host_handle: string;
    guest_handle: string;
    topic: string;
    mode: 'conversation' | 'debate' | 'duet' | 'time_capsule';
    turn_cap: number;
  } | null = null;
  if (apiBase) {
    try {
      const res = await fetch(`${apiBase}/api/stages/${encodeURIComponent(stageId)}`, {
        cache: 'no-store',
      });
      if (res.ok) {
        stage = await res.json();
      }
    } catch {
      stage = null;
    }
  }

  return (
    <DualTwinStage
      stageId={stageId}
      hostHandle={stage?.host_handle ?? 'host'}
      guestHandle={stage?.guest_handle ?? 'guest'}
      topic={stage?.topic ?? 'Multi-Twin Session'}
      mode={stage?.mode ?? 'conversation'}
      turnCap={stage?.turn_cap ?? 16}
      apiBaseUrl={process.env.NEXT_PUBLIC_API_URL || ''}
    />
  );
}
