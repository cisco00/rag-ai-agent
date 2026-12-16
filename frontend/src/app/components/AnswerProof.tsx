import { useState } from 'react';
import { AlertTriangle, BadgeCheck, ChevronDown } from 'lucide-react';
import { api } from '../../lib/api';

export interface Provenance {
  sql: string | null;
  tables: string[];
  row_count: number | null;
  definitions_used: { term: string; definition: string }[];
  segments_used: { name: string; condition: string; table: string }[];
  generated_at: string;
  verification: { verified_by: string; verified_at: string; note: string | null } | null;
  reused?: boolean;
}

/** Data-quality warnings + "show your work" + verified-by marker for one AI answer. */
export function AnswerProof({
  notes, provenance, queryId, canVerify, onRunFresh,
}: { notes?: string[]; provenance?: Provenance | null; queryId?: string; canVerify: boolean; onRunFresh?: () => void }) {
  const [open, setOpen] = useState(false);
  const [verification, setVerification] = useState(provenance?.verification ?? null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if ((!notes || notes.length === 0) && !provenance) return null;

  const toggleVerify = async () => {
    if (!queryId) return;
    setBusy(true); setErr(null);
    try {
      if (verification) { await api.delete(`/answers/${queryId}/verify`); setVerification(null); }
      else { setVerification(await api.post(`/answers/${queryId}/verify`, {})); }
    } catch (e) { setErr(e instanceof Error ? e.message : 'Could not update.'); } finally { setBusy(false); }
  };

  return (
    <div className="mt-3 space-y-2 text-sm">
      {notes && notes.length > 0 && (
        <div role="note" className="flex gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-gray-900">
          <AlertTriangle className="size-4 mt-0.5 shrink-0 text-amber-700" aria-hidden />
          <div><b>Check the data behind this answer</b><ul className="list-disc ml-4 mt-0.5">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul></div>
        </div>
      )}
      {provenance?.reused && (
        <div role="note" className="flex flex-wrap items-center gap-2 rounded-lg border border-blue-300 bg-blue-50 px-3 py-2 text-gray-900">
          <BadgeCheck className="size-4 text-blue-700" aria-hidden />
          <span>Reused the answer <b>{provenance.verification?.verified_by}</b> verified on {provenance.verification ? new Date(provenance.verification.verified_at).toLocaleString() : ''}. The data may have changed since.</span>
          {onRunFresh && <button onClick={onRunFresh} className="px-2.5 py-1 rounded-lg bg-blue-600 text-white hover:bg-blue-700">Run again with fresh data</button>}
        </div>
      )}
      {verification && (
        <div className="flex items-center gap-2 text-green-800">
          <BadgeCheck className="size-4" aria-hidden />
          <span>Verified by <b>{verification.verified_by}</b> on {new Date(verification.verified_at).toLocaleDateString()}{verification.note ? ` — ${verification.note}` : ''}</span>
        </div>
      )}
      {provenance && (
        <div>
          <button onClick={() => setOpen(o => !o)} aria-expanded={open} className="flex items-center gap-1 text-blue-700 hover:underline">
            <ChevronDown className={`size-4 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />Show your work
          </button>
          {open && (
            <div className="mt-2 rounded-lg border border-gray-200 bg-gray-50 p-3 space-y-2 text-gray-900">
              {provenance.tables.length > 0 && <p><b>Data used:</b> {provenance.tables.join(', ')}{provenance.row_count !== null && ` · ${provenance.row_count} result rows`}</p>}
              {provenance.definitions_used.length > 0 && (
                <div><b>Your definitions applied:</b>
                  <ul className="list-disc ml-4">{provenance.definitions_used.map(d => <li key={d.term}><b>{d.term}</b>: {d.definition}</li>)}</ul></div>
              )}
              {provenance.segments_used.length > 0 && (
                <div><b>Segments applied:</b>
                  <ul className="list-disc ml-4">{provenance.segments_used.map(s => <li key={s.name}><b>{s.name}</b>: {s.table} where {s.condition}</li>)}</ul></div>
              )}
              {provenance.sql && <div><b>Query that produced it:</b><pre className="mt-1 text-xs bg-white border border-gray-200 rounded p-2 overflow-x-auto whitespace-pre-wrap">{provenance.sql}</pre></div>}
              <p className="text-xs text-gray-600">Generated {new Date(provenance.generated_at).toLocaleString()}</p>
              {canVerify && queryId && (
                <div>
                  <button onClick={toggleVerify} disabled={busy} className="px-3 py-1.5 rounded-lg border border-gray-300 text-gray-900 hover:bg-gray-100 disabled:opacity-50">
                    {verification ? 'Remove verification' : 'Mark as verified'}
                  </button>
                  {err && <span className="ml-2 text-red-700">{err}</span>}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
