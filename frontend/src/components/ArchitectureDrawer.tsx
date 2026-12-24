"use client";

import React, { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { LimitsSnapshot } from "@/lib/types";

interface Props {
  open: boolean;
  limits: LimitsSnapshot | null;
  onClose: () => void;
}

interface ConnectorRow {
  id: string;
  label: string;
  status: string;
  detail: string;
}

export function ArchitectureDrawer({ open, limits, onClose }: Props) {
  const [connectors, setConnectors] = useState<ConnectorRow[]>([]);

  useEffect(() => {
    if (!open) return;
    api.getConnectors().then((res) => setConnectors(res.connectors)).catch(() => setConnectors([]));
  }, [open]);

  if (!open) return null;

  const badgeCls = (st: string) =>
    st === "connected" || st === "live" || st === "configured"
      ? "pill pill-green"
      : st === "out_of_scope" || st === "unreachable"
        ? "pill pill-red"
        : "pill pill-amber";

  return (
    <div className="drawer-backdrop no-print" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="drawer stack-16" style={{ width: "min(600px, 100%)" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div className="eyebrow" style={{ marginBottom: 2 }}>System Architecture</div>
            <h2 className="serif" style={{ margin: 0, fontSize: 21 }}>Connectors, guardrails &amp; MCP</h2>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>Close</button>
        </div>

        <div className="inset small ink-2">
          <strong>Flow:</strong> Next.js (Vercel) → FastAPI (HTTP 202 + run ID) → Redis Queue → Lightweight Worker (bounded async semaphore) → Read-only Tools / MCP / LLM → PostgreSQL → Code Merge &amp; Grounded Chat.
        </div>

        {connectors.length > 0 && (
          <div className="stack-8">
            <h3 className="card-title">Live connector &amp; MCP status (from /api/connectors/status)</h3>
            <table className="table">
              <thead>
                <tr><th>Connector</th><th>Status</th><th>Detail</th></tr>
              </thead>
              <tbody>
                {connectors.map((c) => (
                  <tr key={c.id}>
                    <td className="strong">{c.label}</td>
                    <td><span className={badgeCls(c.status)}>{c.status.replace(/_/g, " ")}</span></td>
                    <td className="small ink-2">{c.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {limits && (
          <div className="stack-8">
            <h3 className="card-title">Enforced anti-loop &amp; concurrency caps (from /api/limits)</h3>
            <table className="table">
              <thead>
                <tr><th>Guardrail</th><th>Hard Limit</th><th>Why it exists</th></tr>
              </thead>
              <tbody>
                <tr><td>Retries per specialist</td><td className="mono strong">{limits.anti_loop.max_retries_per_task}</td><td>Prevents infinite retry loops</td></tr>
                <tr><td>Peer questions / run</td><td className="mono strong">{limits.anti_loop.max_peer_questions_per_run}</td><td>Stops endless agent chatter</td></tr>
                <tr><td>Peer relay hops</td><td className="mono strong">{limits.anti_loop.max_peer_hops}</td><td>Blocks recursive calls</td></tr>
                <tr><td>Orchestrator loops</td><td className="mono strong">{limits.anti_loop.max_orchestrator_loops}</td><td>Guarantees termination</td></tr>
                <tr><td>Parallel workers / run</td><td className="mono strong">{limits.concurrency.max_concurrent_workers}</td><td>Caps bursts per audit</td></tr>
                <tr><td>Parallel runs / worker</td><td className="mono strong">{limits.concurrency.max_concurrent_runs}</td><td>Queue backpressure</td></tr>
                <tr><td>Nested timeouts</td><td className="mono strong">{limits.timeouts_sec.tool}s / {limits.timeouts_sec.model}s / {limits.timeouts_sec.peer}s / {limits.timeouts_sec.run_total}s</td><td>Tool / Model / Peer / Run</td></tr>
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
