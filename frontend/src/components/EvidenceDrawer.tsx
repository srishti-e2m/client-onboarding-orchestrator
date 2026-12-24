"use client";

import React from "react";
import type { EvidenceRecord } from "@/lib/types";

interface Props {
  record: EvidenceRecord | null;
  runId: string;
  onClose: () => void;
}

export function EvidenceDrawer({ record, runId, onClose }: Props) {
  if (!record) return null;
  return (
    <div className="drawer-backdrop no-print" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="drawer stack-16" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
          <div>
            <div className="eyebrow" style={{ marginBottom: 2 }}>{record.kind_label}</div>
            <h2 className="serif" style={{ margin: 0, fontSize: 20 }}>
              {record.code} · {record.label}
            </h2>
            <div className="tiny mono muted">Run: {runId}</div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>Close</button>
        </div>

        <div className="inset stack-8">
          <div className="tiny muted strong">STORED OBSERVATION</div>
          <div className="small">{record.observation_text}</div>
        </div>

        {record.arithmetic && (
          <div className="inset stack-8" style={{ borderLeft: "3px solid var(--teal)" }}>
            <div className="tiny muted strong">CALCULATION</div>
            <div className="mono">{record.arithmetic}</div>
          </div>
        )}

        <div className="small stack-8">
          <div><span className="muted">Section:</span> <strong>{record.page_section}</strong></div>
          <div><span className="muted">Recorded:</span> <strong>{record.captured_date}</strong></div>
          {record.source_url && (
            <div className="mono" style={{ wordBreak: "break-all" }}>{record.source_url}</div>
          )}
        </div>

        <div className="banner banner-amber small">{record.disclaimer}</div>

        {record.url_approved && record.source_url && (
          <a href={record.source_url} target="_blank" rel="noopener noreferrer" className="btn btn-primary">
            Open public source ↗
          </a>
        )}
      </div>
    </div>
  );
}
