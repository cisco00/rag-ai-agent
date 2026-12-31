import { useState, useEffect, useRef } from 'react';
import {
  Search, Play, RefreshCcw, ChevronDown, ChevronRight,
  CheckCircle, XCircle, Loader2, AlertTriangle, FlaskConical,
  ListChecks, Lightbulb, ChevronLeft, Trash2, RotateCcw, Clock,
  Download, Share2, CalendarClock, Sparkles,
} from 'lucide-react';
import { api } from '../../lib/api';


type ListItem = string | number | { [k: string]: unknown };

/** Render any model-produced value as text — never hand an object to React. */
function asText(v: unknown): string {
  if (v == null) return '';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) return v.map(asText).filter(Boolean).join('; ');
  if (typeof v === 'object') {
    const o = v as Record<string, unknown>;
    for (const k of ['action', 'finding', 'text', 'description', 'title', 'factor', 'summary', 'headline']) {
      if (typeof o[k] === 'string' && o[k]) return o[k] as string;
    }
    return Object.values(o).map(asText).filter(Boolean).join(' — ');
  }
  return String(v);
}

/** A recommendation may be a string or {action, rationale, priority}. */
function RecommendationItem({ r }: { r: ListItem }) {
  if (r && typeof r === 'object') {
    const o = r as Record<string, unknown>;
    const priority = typeof o.priority === 'string' ? o.priority.toLowerCase() : '';
    const color = priority === 'high' ? 'text-red-700 border-red-500/30 bg-red-500/10'
      : priority === 'medium' ? 'text-amber-800 border-amber-500/30 bg-amber-500/10'
      : 'text-gray-700 border-gray-300 bg-gray-100';
    return (
      <>
        <span className="text-gray-800">{asText(o.action ?? r)}</span>
        {priority && <span className={`ml-2 text-xs px-1.5 py-0.5 rounded border ${color}`}>{priority}</span>}
        {typeof o.rationale === 'string' && o.rationale && (
          <span className="block text-sm text-gray-700 mt-0.5">{o.rationale}</span>
        )}
        {o.evidence_step != null && (
          <span className="block text-xs text-gray-600 mt-0.5">Based on step #{String(o.evidence_step)}</span>
        )}
      </>
    );
  }
  return <>{asText(r)}</>;
}

// ── Types ─────────────────────────────────────────────────────────────────────

interface InvStep {
  id: string;
  step_number: number;
  sub_question: string;
  status: string;
  finding?: string;
  sql_query?: string;
  result_rows?: any[];
  error_message?: string;
  started_at?: string;
  completed_at?: string;
}

interface Investigation {
  id: string;
  question: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  headline?: string;
  summary?: string;
  // The model sometimes returns objects instead of plain strings, so accept both.
  key_findings?: ListItem[];
  contributing_factors?: ListItem[];
  business_impact?: ListItem;
  recommendations?: ListItem[];
  confidence?: string;
  evidence?: { steps_total?: number; steps_ok?: number; steps_failed?: number; unsupported?: string[]; reason?: string; partial?: boolean };
  follow_ups?: string[];
  plan?: { sub_question: string }[];
  steps?: InvStep[];
  step_count?: number;
  created_at: string;
  completed_at?: string;
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const statusColor = (s: string) => {
  if (s === 'completed') return 'text-emerald-600';
  if (s === 'failed' || s === 'cancelled') return 'text-red-700';
  if (s === 'running') return 'text-blue-600';
  return 'text-gray-700';
};

const statusIcon = (s: string) => {
  if (s === 'completed') return <CheckCircle size={14} className="text-emerald-600" />;
  if (s === 'failed') return <XCircle size={14} className="text-red-700" />;
  if (s === 'cancelled') return <XCircle size={14} className="text-gray-700" />;
  if (s === 'running') return <Loader2 size={14} className="text-blue-600 animate-spin" />;
  return <Clock size={14} className="text-gray-700" />;
};

const confidencePill = (c?: string) => {
  const map: Record<string, string> = {
    high: 'bg-emerald-500/15 text-emerald-700 border-emerald-500/30',
    medium: 'bg-amber-500/15 text-amber-800 border-amber-500/30',
    low: 'bg-red-500/15 text-red-700 border-red-500/30',
  };
  return map[c ?? ''] ?? 'bg-gray-200 text-gray-700 border-gray-300';
};

const relativeTime = (iso: string) => {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
};

// ── Sub-components ─────────────────────────────────────────────────────────────

function StepRow({ step }: { step: InvStep }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-gray-300 rounded-lg overflow-hidden">
      <button
        onClick={() => setOpen(o => !o)}
        className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-gray-100 transition-colors"
      >
        {statusIcon(step.status)}
        <span className="text-xs font-mono text-gray-700 shrink-0">#{step.step_number}</span>
        <span className="text-sm text-gray-800 flex-1 min-w-0 truncate">{step.sub_question}</span>
        {step.finding && <span className="text-xs text-gray-700 hidden lg:block max-w-xs truncate">{step.finding}</span>}
        {open ? <ChevronDown size={14} className="text-gray-700 shrink-0" /> : <ChevronRight size={14} className="text-gray-700 shrink-0" />}
      </button>
      {open && (
        <div className="px-4 pb-4 space-y-3 border-t border-gray-300 pt-3">
          {step.finding && (
            <div>
              <p className="text-sm text-gray-700 mb-1">Finding</p>
              <p className="text-sm text-gray-800">{step.finding}</p>
            </div>
          )}
          {step.sql_query && (
            <div>
              <p className="text-sm text-gray-700 mb-1">SQL</p>
              <pre className="text-xs bg-gray-100 rounded p-3 overflow-x-auto text-blue-700 whitespace-pre-wrap">{step.sql_query}</pre>
            </div>
          )}
          {step.result_rows && step.result_rows.length > 0 && (
            <div>
              <p className="text-sm text-gray-700 mb-1">Sample rows ({step.result_rows.length})</p>
              <div className="overflow-x-auto rounded border border-gray-300">
                <table className="text-xs w-full">
                  <thead><tr>{Object.keys(step.result_rows[0]).map(k => <th key={k} className="px-2 py-1 text-left text-gray-700 border-b border-gray-300 bg-gray-100">{k}</th>)}</tr></thead>
                  <tbody>{step.result_rows.map((row, i) => <tr key={i} className="border-b border-gray-300 last:border-0">{Object.values(row).map((v: any, j) => <td key={j} className="px-2 py-1 text-gray-700">{String(v ?? '')}</td>)}</tr>)}</tbody>
                </table>
              </div>
            </div>
          )}
          {step.error_message && (
            <p className="text-xs text-red-700 bg-red-500/10 rounded p-2">{step.error_message}</p>
          )}
        </div>
      )}
    </div>
  );
}

function InvestigationDetail({
  inv,
  onBack,
  onDelete,
  onRetry,
  onAsk,
}: {
  inv: Investigation;
  onBack: () => void;
  onDelete: (id: string) => void;
  onRetry: (id: string) => Promise<boolean>;
  onAsk: (q: string) => void;
}) {
  const [shareMsg, setShareMsg] = useState('');
  const download = async (format: 'pdf' | 'md') => {
    try {
      const blob = await api.getBlob(`/investigations/${inv.id}/export?format=${format}`);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = `vela-investigation.${format}`; a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) { setShareMsg(e?.message ?? 'Export failed'); }
  };
  const share = async () => {
    try {
      const r = await api.post<{ path: string }>(`/investigations/${inv.id}/share`);
      const base = (import.meta as any).env?.VITE_API_URL || window.location.origin;
      const link = `${String(base).replace(/\/$/, '')}${r.path}`;
      try { await navigator.clipboard.writeText(link); setShareMsg('Link copied — anyone with it can read this report'); }
      catch { setShareMsg(link); }
    } catch (e: any) { setShareMsg(e?.message ?? 'Could not create link'); }
  };
  const [full, setFull] = useState<Investigation>(inv);
  const [loading, setLoading] = useState(inv.status === 'running' || inv.status === 'queued');
  const [liveStep, setLiveStep] = useState<string>('');
  const esRef = useRef<EventSource | null>(null);
  const [runKey, setRunKey] = useState(0);   // bumped on Retry to reopen the live stream

  const handleRetryClick = async () => {
    const ok = await onRetry(full.id);
    if (!ok) return;
    // Same id is re-run: reset local state and reconnect the stream.
    setFull(prev => ({ ...prev, status: 'queued', step_count: 0, steps: [], headline: undefined } as Investigation));
    setLoading(true);
    setLiveStep('');
    setRunKey(k => k + 1);
  };

  // Fetch the complete investigation (used once on mount and after terminal events)
  const fetchFull = async () => {
    try {
      const data = await api.get<Investigation>(`/investigations/${inv.id}`);
      setFull(data);
    } catch { /* ignore */ }
  };

  useEffect(() => {
    // Always fetch the latest full state on mount
    fetchFull();

    const isActive = runKey > 0 || inv.status === 'running' || inv.status === 'queued';
    if (!isActive) return;

    let cancelled = false;
    let es: EventSource | null = null;

    // Exchange our real credentials for a single-use stream ticket, so the
    // JWT / API key never appear in a URL.
    const connect = async () => {
      try {
        const { ticket } = await api.post<{ ticket: string }>(
          `/investigations/${inv.id}/stream-ticket`);
        if (cancelled) return;
        const base = (window as any).__VELA_API_URL__
          || (import.meta as any).env?.VITE_API_URL || 'http://localhost:8000';
        es = new EventSource(
          `${base}/investigations/${inv.id}/stream?ticket=${encodeURIComponent(ticket)}`);
        esRef.current = es;
        attach(es);
      } catch {
        // Could not open a stream — fall back to a single refresh
        setTimeout(fetchFull, 3000);
      }
    };

    const attach = (es: EventSource) => {
    es.onmessage = (e) => {
      try {
        const event = JSON.parse(e.data) as {
          type: string;
          step?: number;
          sub_question?: string;
          finding?: string;
          headline?: string;
          key_findings?: string[];
          recommendations?: string[];
          confidence?: string;
          step_count?: number;
          message?: string;
        };

        if (event.type === 'step_completed') {
          // Append the new step optimistically
          setFull(prev => ({
            ...prev,
            step_count: event.step ?? prev.step_count,
            steps: [
              ...(prev.steps ?? []),
              {
                id: `live-${event.step}`,
                step_number: event.step!,
                sub_question: event.sub_question ?? '',
                finding: event.finding,
                status: 'completed',
              } as any,
            ],
          }));
          setLiveStep(event.sub_question ?? '');
        } else if (event.type === 'completed') {
          setFull(prev => ({
            ...prev,
            status: 'completed',
            headline: event.headline ?? prev.headline,
            key_findings: event.key_findings ?? prev.key_findings,
            recommendations: event.recommendations ?? prev.recommendations,
            confidence: event.confidence ?? prev.confidence,
            step_count: event.step_count ?? prev.step_count,
          }));
          setLoading(false);
          setLiveStep('');
          es.close();
          // Fetch the full record to get all fields (steps, factors, etc.)
          fetchFull();
        } else if (event.type === 'failed' || event.type === 'cancelled') {
          setFull(prev => ({
            ...prev,
            status: event.type as 'failed' | 'cancelled',
          }));
          setLoading(false);
          setLiveStep('');
          es.close();
          fetchFull();
        } else if (event.type === 'budget_exceeded') {
          setLiveStep('Budget reached — synthesising results…');
        }
      } catch { /* ignore malformed event */ }
    };

    es.onerror = () => {
      // SSE connection dropped — fall back to a single poll in 3s
      es.close();
      setLiveStep('');
      setTimeout(fetchFull, 3000);
    };

    };

    connect();

    return () => {
      cancelled = true;
      es?.close();
      esRef.current = null;
    };
  }, [inv.id, runKey]);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Header */}
      <div className="flex items-center gap-3 px-6 py-4 border-b border-gray-300 shrink-0">
        <button onClick={onBack} className="text-gray-700 hover:text-gray-800 transition-colors">
          <ChevronLeft size={20} />
        </button>
        <div className="flex-1 min-w-0">
          <h2 className="text-sm font-semibold text-gray-900 truncate">{full.question}</h2>
          <div className="flex items-center gap-2 mt-0.5">
            {statusIcon(full.status)}
            <span className={`text-xs ${statusColor(full.status)}`}>{full.status}</span>
            <span className="text-xs text-gray-700">·</span>
            <span className="text-xs text-gray-700">{relativeTime(full.created_at)}</span>
            {full.confidence && (
              <>
                <span className="text-xs text-gray-700">·</span>
                <span className={`text-xs px-1.5 py-0.5 rounded border ${confidencePill(full.confidence)}`}>
                  {full.confidence} confidence
                </span>
              </>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {full.status === 'completed' && (
            <>
              <button onClick={() => download('pdf')} title="Download PDF" className="flex items-center gap-1 px-2.5 py-1.5 text-xs text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-100"><Download size={12} /> PDF</button>
              <button onClick={() => download('md')} title="Download Markdown" className="hidden sm:flex items-center gap-1 px-2.5 py-1.5 text-xs text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-100"><Download size={12} /> MD</button>
              <button onClick={share} title="Copy a read-only link" className="flex items-center gap-1 px-2.5 py-1.5 text-xs text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-100"><Share2 size={12} /> Share</button>
            </>
          )}
          {(full.status === 'failed') && (
            <button onClick={handleRetryClick} className="flex items-center gap-1.5 px-3 py-1.5 text-xs bg-blue-600/20 hover:bg-blue-600/30 text-blue-700 border border-blue-500/30 rounded-lg transition-colors">
              <RotateCcw size={12} /> Retry
            </button>
          )}
          <button onClick={() => onDelete(full.id)} className="p-1.5 text-gray-700 hover:text-red-700 transition-colors">
            <Trash2 size={16} />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-6">
        {/* Live progress */}
        {loading && (
          <div className="flex items-center gap-3 p-4 bg-blue-500/10 border border-blue-500/20 rounded-xl">
            <Loader2 size={18} className="text-blue-600 animate-spin shrink-0" />
            <div className="flex-1 min-w-0">
              <p className="text-sm text-blue-700 font-medium">Investigation in progress…</p>
              {liveStep
                ? <p className="text-xs text-gray-700 mt-0.5 truncate">▶ {liveStep}</p>
                : <p className="text-xs text-gray-700 mt-0.5">
                    {(full.plan && full.plan.length > 0)
                      ? `Working on step ${Math.min((full.step_count ?? 0) + 1, full.plan.length)} of ${full.plan.length}: ${full.plan[Math.min(full.step_count ?? 0, full.plan.length - 1)]?.sub_question ?? ''}`
                      : 'Checking your database and planning the investigation…'}
                  </p>
              }
            </div>
          </div>
        )}

        {shareMsg && <p className="text-xs text-emerald-700 break-all">{shareMsg}</p>}

        {/* Evidence quality */}
        {full.status === 'completed' && full.evidence && (full.evidence.partial || (full.evidence.unsupported?.length ?? 0) > 0) && (
          <div className="p-3 bg-amber-500/10 border border-amber-500/30 rounded-xl text-xs text-amber-900 space-y-1">
            <p className="font-semibold flex items-center gap-1.5"><AlertTriangle size={12} /> Check before relying on this report</p>
            {full.evidence.partial && <p>{full.evidence.steps_failed} of {full.evidence.steps_total} steps could not get data, so those parts were not checked.</p>}
            {(full.evidence.unsupported?.length ?? 0) > 0 && (
              <p>These statements include figures that were not found in the step data: {full.evidence.unsupported!.map(u => `“${u}”`).join('; ')}</p>
            )}
          </div>
        )}

        {/* Headline */}
        {full.headline && (
          <div className="p-4 bg-gray-100 rounded-xl border border-gray-300">
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-1">Headline</p>
            <p className="text-base font-semibold text-gray-900">{asText(full.headline)}</p>
          </div>
        )}

        {/* Summary */}
        {full.summary && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-2">Summary</p>
            <p className="text-sm text-gray-800 leading-relaxed">{asText(full.summary)}</p>
          </div>
        )}

        {/* Key findings */}
        {full.key_findings && full.key_findings.length > 0 && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-2 flex items-center gap-1.5"><ListChecks size={12} /> Key Findings</p>
            <ul className="space-y-2">
              {full.key_findings.map((f, i) => (
                <li key={i} className="flex gap-2 text-sm text-gray-700">
                  <span className="text-blue-600 mt-0.5 shrink-0">•</span> <span>{asText(f)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Contributing factors */}
        {full.contributing_factors && full.contributing_factors.length > 0 && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-2 flex items-center gap-1.5"><AlertTriangle size={12} /> Contributing Factors</p>
            <ul className="space-y-2">
              {full.contributing_factors.map((f, i) => (
                <li key={i} className="flex gap-2 text-sm text-gray-700">
                  <span className="text-amber-800 mt-0.5 shrink-0">•</span> <span>{asText(f)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Business impact */}
        {full.business_impact && (
          <div className="p-4 bg-amber-500/8 border border-amber-500/20 rounded-xl">
            <p className="text-xs text-amber-800/80 uppercase tracking-wider mb-1.5">Business Impact</p>
            <p className="text-sm text-gray-800">{asText(full.business_impact)}</p>
          </div>
        )}

        {/* Recommendations */}
        {full.recommendations && full.recommendations.length > 0 && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-2 flex items-center gap-1.5"><Lightbulb size={12} /> Recommendations</p>
            <ul className="space-y-2">
              {full.recommendations.map((r, i) => (
                <li key={i} className="flex gap-2 text-sm text-gray-700">
                  <span className="text-emerald-600 mt-0.5 shrink-0">•</span> <span className="min-w-0"><RecommendationItem r={r} /></span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Follow-ups */}
        {full.follow_ups && full.follow_ups.length > 0 && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-2 flex items-center gap-1.5"><Sparkles size={12} /> Investigate next</p>
            <div className="flex flex-wrap gap-2">
              {full.follow_ups.map((q, i) => (
                <button key={i} onClick={() => onAsk(q)} className="text-xs px-3 py-1.5 rounded-full border border-blue-500/30 text-blue-700 hover:bg-blue-500/10 text-left">{q}</button>
              ))}
            </div>
          </div>
        )}

        {/* Steps */}
        {full.steps && full.steps.length > 0 && (
          <div>
            <p className="text-xs font-semibold text-gray-700 uppercase tracking-wider mb-3 flex items-center gap-1.5"><FlaskConical size={12} /> Reasoning Steps ({full.steps.length})</p>
            <div className="space-y-2">
              {full.steps.map(step => <StepRow key={step.id} step={step} />)}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

export function InvestigationsCenter() {
  const [list, setList] = useState<Investigation[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Investigation | null>(null);
  const [question, setQuestion] = useState('');
  const [launching, setLaunching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchList = async () => {
    try {
      const data = await api.get<{ investigations: Investigation[] }>('/investigations?limit=30');
      setList(data.investigations ?? []);
    } catch (e: any) {
      setError(e?.message ?? 'Failed to load');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchList();
    pollRef.current = setInterval(() => {
      // Lightweight poll — only refresh if anything is running
      setList(prev => {
        if (prev.some(i => i.status === 'running' || i.status === 'queued')) {
          fetchList();
        }
        return prev;
      });
    }, 5000);
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, []);

  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [freq, setFreq] = useState<'once' | 'daily' | 'weekly' | 'monthly'>('once');
  const [schedules, setSchedules] = useState<{ id: number; question: string; frequency: string; next_run: string }[]>([]);
  const loadSchedules = () => api.get<any[]>('/investigations/schedules').then(setSchedules).catch(() => {});
  useEffect(() => {
    api.get<{ questions: string[] }>('/investigations/suggestions').then(r => setSuggestions(r.questions ?? [])).catch(() => {});
    loadSchedules();
  }, []);
  const askFollowUp = async (q: string) => {
    try { await api.post('/investigations', { question: q, async_mode: true }); } catch { /* shown in list */ }
    setSelected(null); fetchList();
  };

  const launch = async () => {
    if (!question.trim() || launching) return;
    setLaunching(true);
    setError(null);
    try {
      await api.post('/investigations', { question: question.trim(), async_mode: true });
      if (freq !== 'once') { await api.post('/investigations/schedules', { question: question.trim(), frequency: freq }); loadSchedules(); }
      setQuestion('');
      await fetchList();
    } catch (e: any) {
      setError(e?.message ?? 'Failed to launch');
    } finally {
      setLaunching(false);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.delete(`/investigations/${id}`);
      setSelected(null);
      await fetchList();
    } catch { /* ignore */ }
  };

  const handleRetry = async (id: string): Promise<boolean> => {
    try {
      await api.post(`/investigations/${id}/retry`, {});
      fetchList();
      return true;
    } catch {
      return false;
    }
  };

  if (selected) {
    return (
      <InvestigationDetail
        inv={selected}
        onBack={() => { setSelected(null); fetchList(); }}
        onDelete={handleDelete}
        onRetry={handleRetry}
        onAsk={askFollowUp}
      />
    );
  }

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Header */}
      <div className="px-6 py-5 border-b border-gray-300 shrink-0">
        <div className="flex items-center gap-3 mb-4">
          <div className="w-8 h-8 rounded-lg bg-blue-500/15 flex items-center justify-center">
            <FlaskConical size={16} className="text-blue-600" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-gray-900">Investigations</h1>
            <p className="text-xs text-gray-700">AI-powered multi-step root cause analysis</p>
          </div>
          <button onClick={fetchList} className="ml-auto p-2 text-gray-700 hover:text-gray-800 transition-colors">
            <RefreshCcw size={16} />
          </button>
        </div>

        {/* Launch form */}
        <div className="flex gap-2">
          <div className="flex-1 relative">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-700" />
            <input
              value={question}
              onChange={e => setQuestion(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && launch()}
              placeholder="e.g. Why did revenue drop last week?"
              className="w-full pl-9 pr-4 py-2.5 text-sm bg-gray-100 border border-gray-300 rounded-xl text-gray-800 placeholder-gray-500 focus:outline-none focus:border-blue-500/50 focus:ring-1 focus:ring-blue-500/20"
            />
          </div>
          <button
            onClick={launch}
            disabled={!question.trim() || launching}
            className="flex items-center gap-2 px-4 py-2.5 text-sm font-medium bg-blue-600 hover:bg-blue-500 disabled:bg-gray-200 disabled:text-gray-700 text-white rounded-xl transition-colors shrink-0"
          >
            {launching ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
            Investigate
          </button>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <CalendarClock size={13} className="text-gray-600" />
          <select value={freq} onChange={e => setFreq(e.target.value as any)} className="text-xs bg-gray-100 border border-gray-300 rounded-lg px-2 py-1 text-gray-700">
            <option value="once">Run once</option><option value="daily">Repeat daily</option>
            <option value="weekly">Repeat weekly</option><option value="monthly">Repeat monthly</option>
          </select>
          {suggestions.slice(0, 4).map((q, i) => (
            <button key={i} onClick={() => setQuestion(q)} className="text-xs px-2.5 py-1 rounded-full border border-gray-300 text-gray-700 hover:bg-gray-100 text-left">{q}</button>
          ))}
        </div>
        {schedules.length > 0 && (
          <div className="mt-2 space-y-1">
            {schedules.map(sc => (
              <div key={sc.id} className="flex items-center gap-2 text-xs text-gray-700">
                <CalendarClock size={12} /> <span className="truncate">{sc.question}</span>
                <span className="text-gray-500 shrink-0">· {sc.frequency}</span>
                <button onClick={async () => { await api.delete(`/investigations/schedules/${sc.id}`); loadSchedules(); }} className="ml-auto text-gray-500 hover:text-red-700"><Trash2 size={12} /></button>
              </div>
            ))}
          </div>
        )}
        {error && <p className="mt-2 text-xs text-red-700">{error}</p>}
      </div>

      {/* List */}
      <div className="flex-1 overflow-y-auto">
        {loading ? (
          <div className="flex justify-center items-center h-32">
            <Loader2 size={20} className="animate-spin text-gray-700" />
          </div>
        ) : list.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-48 text-center px-6">
            <FlaskConical size={32} className="text-gray-700 mb-3" />
            <p className="text-gray-700 text-sm">No investigations yet</p>
            <p className="text-gray-700 text-xs mt-1">Ask a why/what/how business question above to start one</p>
          </div>
        ) : (
          <div className="divide-y divide-gray-200">
            {list.map(inv => (
              <button
                key={inv.id}
                onClick={() => setSelected(inv)}
                className="w-full flex items-start gap-4 px-6 py-4 text-left hover:bg-gray-100 transition-colors"
              >
                <div className="mt-0.5 shrink-0">{statusIcon(inv.status)}</div>
                <div className="flex-1 min-w-0">
                  <p className="text-sm text-gray-800 font-medium truncate">{inv.headline ?? inv.question}</p>
                  {inv.headline && <p className="text-xs text-gray-700 truncate mt-0.5">{inv.question}</p>}
                  <div className="flex items-center gap-3 mt-1.5">
                    <span className={`text-xs ${statusColor(inv.status)}`}>{inv.status}</span>
                    {inv.step_count != null && <span className="text-xs text-gray-700">{inv.step_count} steps</span>}
                    <span className="text-xs text-gray-700">{relativeTime(inv.created_at)}</span>
                    {inv.confidence && (
                      <span className={`text-xs px-1.5 py-0.5 rounded border ${confidencePill(inv.confidence)}`}>
                        {inv.confidence}
                      </span>
                    )}
                  </div>
                </div>
                <ChevronRight size={16} className="text-gray-700 mt-1 shrink-0" />
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
