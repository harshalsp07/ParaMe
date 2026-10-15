'use client';

import React, { useMemo, useState } from 'react';
import { Pin } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface GraphNode {
  id: string;
  label: string;
  memory_type: string;
  is_pinned: boolean;
  salience: number;
  entity_tags: string[];
  visibility: string;
  expired: boolean;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
  expired: boolean;
}

export interface MemoryGraphViewProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  onSelectNode?: (nodeId: string) => void;
  className?: string;
}

const NODE_COLORS: Record<string, string> = {
  core_value: 'var(--accent-signal)',
  boundary: 'var(--accent-signal)',
  experience: 'var(--accent-oxide)',
  episode: 'var(--accent-oxide)',
  state: 'var(--state-warn)',
  stance: 'var(--state-live)',
  preference: 'var(--ink-secondary)',
  qa_pair: 'var(--state-live)',
  world_fact: 'var(--ink-primary)',
};

export function MemoryGraphView({
  nodes,
  edges,
  onSelectNode,
  className,
}: MemoryGraphViewProps) {
  const [hideExpired, setHideExpired] = useState(true);
  const [showEdges, setShowEdges] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState<string>('all');

  const visibleNodes = useMemo(() => {
    return nodes.filter((n) => {
      if (hideExpired && n.expired) return false;
      if (typeFilter !== 'all' && n.memory_type !== typeFilter) return false;
      return true;
    });
  }, [nodes, hideExpired, typeFilter]);

  const positions = useMemo(() => {
    const map = new Map<string, { x: number; y: number }>();
    const cx = 400;
    const cy = 220;
    const pinned = visibleNodes.filter((n) => n.is_pinned);
    const others = visibleNodes.filter((n) => !n.is_pinned);

    pinned.forEach((n, idx) => {
      const angle = (idx / Math.max(1, pinned.length)) * Math.PI * 2 - Math.PI / 2;
      const rx = pinned.length === 1 ? 0 : 88;
      const ry = pinned.length === 1 ? 0 : 62;
      map.set(n.id, { x: cx + Math.cos(angle) * rx, y: cy + Math.sin(angle) * ry });
    });

    others.forEach((n, idx) => {
      const ring = Math.floor(idx / 12);
      const posInRing = idx % 12;
      const countInRing = Math.min(12, others.length - ring * 12);
      const angle = (posInRing / Math.max(1, countInRing)) * Math.PI * 2 + ring * 0.35;
      const rx = 205 + ring * 78;
      const ry = 135 + ring * 44;
      map.set(n.id, {
        x: Math.max(36, Math.min(764, cx + Math.cos(angle) * rx)),
        y: Math.max(36, Math.min(404, cy + Math.sin(angle) * ry)),
      });
    });
    return map;
  }, [visibleNodes]);

  const visibleEdges = useMemo(() => {
    if (!showEdges) return [];
    const nodeSet = new Set(visibleNodes.map((n) => n.id));
    return edges.filter((e) => nodeSet.has(e.source) && nodeSet.has(e.target));
  }, [edges, visibleNodes, showEdges]);

  const selectedNode = visibleNodes.find((n) => n.id === selectedId) ?? null;
  const connectedEdges = selectedNode
    ? visibleEdges.filter((e) => e.source === selectedNode.id || e.target === selectedNode.id)
    : [];
  const availableTypes = useMemo(() => {
    return Array.from(new Set(nodes.map((n) => n.memory_type))).sort();
  }, [nodes]);

  return (
    <div className={cn('space-y-4', className)}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setTypeFilter('all')}
            className={cn(
              'rounded-[6px] border px-2.5 py-1 text-[11px] font-medium transition-colors',
              typeFilter === 'all'
                ? 'border-signal bg-signal-wash text-signal'
                : 'border-hairline bg-well text-ink-secondary hover:text-ink-primary'
            )}
          >
            All ({nodes.length})
          </button>
          {availableTypes.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTypeFilter(t)}
              className={cn(
                'rounded-[6px] border px-2.5 py-1 text-[11px] font-medium transition-colors',
                typeFilter === t
                  ? 'border-strong bg-raised text-ink-primary'
                  : 'border-hairline bg-well text-ink-secondary hover:text-ink-primary'
              )}
            >
              {t.replace('_', ' ')}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 text-[11px]">
          <label className="flex cursor-pointer items-center gap-1.5 text-ink-secondary">
            <input
              type="checkbox"
              checked={hideExpired}
              onChange={(e) => setHideExpired(e.target.checked)}
            />
            Hide expired
          </label>
          <label className="flex cursor-pointer items-center gap-1.5 text-ink-secondary">
            <input
              type="checkbox"
              checked={showEdges}
              onChange={(e) => setShowEdges(e.target.checked)}
            />
            Show edges
          </label>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="overflow-hidden rounded-[var(--radius-card)] border border-hairline bg-chassis lg:col-span-8">
          <svg
            viewBox="0 0 800 440"
            className="h-[360px] w-full sm:h-[420px]"
            role="img"
            aria-label="Memory relationship graph"
          >
            {visibleEdges.map((edge) => {
              const a = positions.get(edge.source);
              const b = positions.get(edge.target);
              if (!a || !b) return null;
              const isSupersede = edge.relation === 'supersedes';
              return (
                <line
                  key={edge.id}
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  stroke={isSupersede ? 'var(--accent-signal)' : 'var(--border-strong)'}
                  strokeWidth={isSupersede ? 1.5 : 1}
                  strokeDasharray={isSupersede ? '4 4' : undefined}
                  opacity={edge.expired ? 0.35 : 0.8}
                />
              );
            })}

            {visibleNodes.map((node) => {
              const pos = positions.get(node.id);
              if (!pos) return null;
              const isSelected = node.id === selectedId;
              const radius = node.is_pinned ? 11 : 6 + node.salience * 4;
              const fill = NODE_COLORS[node.memory_type] ?? 'var(--ink-primary)';
              return (
                <g
                  key={node.id}
                  transform={`translate(${pos.x}, ${pos.y})`}
                  className="cursor-pointer"
                  onClick={() => setSelectedId(node.id)}
                  role="button"
                  tabIndex={0}
                  aria-label={`${node.memory_type}: ${node.label}`}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setSelectedId(node.id);
                    }
                  }}
                >
                  {isSelected && (
                    <circle
                      r={radius + 5}
                      fill="none"
                      stroke="var(--accent-signal)"
                      strokeWidth="1.5"
                    />
                  )}
                  <circle
                    r={radius}
                    fill={fill}
                    opacity={node.expired ? 0.38 : 0.92}
                    stroke="var(--bg-void)"
                    strokeWidth="1.5"
                  />
                  {(node.is_pinned || isSelected) && (
                    <text
                      y={radius + 14}
                      textAnchor="middle"
                      fontSize="10"
                      fill="var(--ink-secondary)"
                      fontFamily="var(--font-sans), Archivo, system-ui, sans-serif"
                    >
                      {node.label.slice(0, 24)}
                      {node.label.length > 24 ? '…' : ''}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
        </div>

        <aside className="rounded-[var(--radius-card)] border border-hairline bg-chassis p-4 lg:col-span-4">
          {selectedNode ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <span className="rounded-[6px] border border-strong bg-well px-2 py-0.5 font-mono text-[10px] text-ink-secondary">
                  {selectedNode.memory_type.replace('_', ' ')}
                </span>
                {selectedNode.is_pinned && (
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-signal">
                    <Pin className="h-3 w-3" aria-hidden="true" />
                    Pinned
                  </span>
                )}
              </div>
              <p className="text-[13px] leading-relaxed text-ink-primary">{selectedNode.label}</p>
              {selectedNode.entity_tags.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {selectedNode.entity_tags.map((tag) => (
                    <span
                      key={tag}
                      className="rounded-[6px] border border-hairline bg-well px-2 py-0.5 font-mono text-[10px] text-ink-muted"
                    >
                      #{tag}
                    </span>
                  ))}
                </div>
              )}
              <div className="border-t border-hairline pt-2.5 text-[11px] text-ink-secondary">
                <div>Visibility: {selectedNode.visibility}</div>
                <div>Connections: {connectedEdges.length}</div>
                {selectedNode.expired && <div className="text-state-warn">Superseded / expired</div>}
              </div>
              {onSelectNode && (
                <button
                  type="button"
                  onClick={() => onSelectNode(selectedNode.id)}
                  className="caliper-btn-ghost w-full text-xs"
                >
                  Open in Vault
                </button>
              )}
            </div>
          ) : (
            <p className="text-[13px] leading-relaxed text-ink-secondary">
              Select a node to inspect its type, tags, temporal status, and graph links. Pinned core
              values stay anchored at the center.
            </p>
          )}
        </aside>
      </div>
    </div>
  );
}
