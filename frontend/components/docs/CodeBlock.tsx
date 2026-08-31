'use client';

import React, { useState } from 'react';
import { Check, Copy } from 'lucide-react';

export interface CodeBlockProps {
  code: string;
  label?: string;
}

export function CodeBlock({ code, label }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="overflow-hidden rounded-[12px] border border-hairline bg-void">
      {label && (
        <div className="flex items-center justify-between border-b border-hairline bg-chassis px-3.5 py-2">
          <span className="font-mono text-[11px] text-ink-secondary">{label}</span>
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1.5 rounded-[6px] border border-hairline bg-well px-2 py-1 font-mono text-[10px] font-medium text-ink-secondary transition-colors hover:border-strong hover:text-ink-primary"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3 text-state-live" aria-hidden="true" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" aria-hidden="true" />
                <span>Copy</span>
              </>
            )}
          </button>
        </div>
      )}
      <pre className="overflow-x-auto p-4 font-mono text-[12px] leading-relaxed text-ink-primary">
        <code>{code}</code>
      </pre>
    </div>
  );
}
