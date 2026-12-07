import { useState, useEffect } from 'react';
import {
  Lightbulb, CheckCircle, XCircle, Loader2, RefreshCcw,
  ChevronDown, User, PlusCircle, Filter,
  ArrowRight, Circle,
} from 'lucide-react';
import { api } from '../../lib/api';

// ── Types ─────────────────────────────────────────────────────────────────────

type RecStatus = 'new' | 'accepted' | 'in_progress' | 'completed' | 'dismissed';
type RecPriority = 'high' | 'medium' | 'low';
type RecSource = 'investigation' | 'insight' | 'manual';

interface Recommendation {
  id: string;
  action: string;
  rationale: string;
  priority: RecPriority;
  status: RecStatus;
  source: RecSource;
  source_id?: string;
  business_impact?: string;
  assigned_to?: string;
  assigned_at?: string;
  outcome_notes?: string;
  dismissed_reason?: string;
  created_at: string;
  updated_at: string;
  completed_at?: string;
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const priorityColor = (p: RecPriority) =>
  p === 'high' ? 'text-red-400 bg-red-500/10 border-red-500/30'
  : p === 'medium' ? 'text-amber-400 bg-amber-500/10 border-amber-500/30'
  : 'text-slate-400 bg-slate-700/40 border-slate-600/40';

const statusColor = (s: RecStatus) =>
  s === 'completed' ? 'text-emerald-400'
  : s === 'dismissed' ? 'text-slate-500 line-through'
  : s === 'in_progress' ? 'text-blue-400'
  : s === 'accepted' ? 'text-sky-400'
  : 'text-slate-300';

const statusIcon = (s: RecStatus) => {
  if (s === 'completed') return <CheckCircle size={14} className="text-emerald-400" />;
  if (s === 'dismissed') return <XCircle size={14} className="text-slate-500" />;
  if (s === 'in_progress') return <Loader2 size={14} className="text-blue-400 animate-spin" />;
  if (s === 'accepted') return <ArrowRight size={14} className="text-sky-400" />;
  return <Circle size={14} className="text-slate-500" />;
};

const sourceLabel = (s: RecSource) =>
  s === 'investigation' ? '🔬 Investigation' : s === 'insight' ? '📊 Insight' : '✏️ Manual';

const relativeTime = (iso: string) => {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
};

// ── Status transition map ─────────────────────────────────────────────────────

const nextStatuses: Record<RecStatus, RecStatus[]> = {
  new: ['accepted', 'dismissed'],
  accepted: ['in_progress', 'dismissed'],
  in_progress: ['completed', 'dismissed'],
  completed: [],
  dismissed: [],
};

// ── Card component ─────────────────────────────────────────────────────────────

function RecCard({ rec, onStatusChange, onAssign }: {
  rec: Recommendation;
  onStatusChange: (id: string, status: RecStatus, extra?: { dismissed_reason?: string; outcome_notes?: string }) => void;
  onAssign: (id: string, to: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [assignInput, setAssignInput] = useState('');
  const [showAssign, setShowAssign] = useState(false);
  const [outcomeInput, setOutcomeInput] = useState('');
  const [showOutcome, setShowOutcome] = useState(false);

  const nexts = nextStatuses[rec.status];

  return (
    <div className={`border rounded-xl overflow-hidden transition-colors ${
      rec.status === 'dismissed' ? 'border-slate-700/30 opacity-60' : 'border-slate-700/60'
    }`}>
      {/* Priority stripe */}
      <div className={`h-0.5 ${rec.priority === 'high' ? 'bg-red-500' : rec.priority === 'medium' ? 'bg-amber-500' : 'bg-slate-600'}`} />

      <div className="px-4 py-3">
        {/* Top row */}
        <div className="flex items-start gap-3">
          <div className="mt-0.5 shrink-0">{statusIcon(rec.status)}</div>
          <div className="flex-1 min-w-0">
            <p className={`text-sm font-medium leading-snug ${statusColor(rec.status)}`}>{rec.action}</p>
            <div className="flex flex-wrap items-center gap-2 mt-1.5">
              <span className={`text-xs px-1.5 py-0.5 rounded border ${priorityColor(rec.priority)}`}>{rec.priority}</span>
              <span className="text-xs text-slate-500">{sourceLabel(rec.source)}</span>
              <span className="text-xs text-slate-600">·</span>
              <span className="text-xs text-slate-500">{relativeTime(rec.created_at)}</span>
              {rec.assigned_to && (
                <>
                  <span className="text-xs text-slate-600">·</span>
                  <span className="text-xs text-slate-400 flex items-center gap-1"><User size={10} />{rec.assigned_to}</span>
                </>
              )}
            </div>
          </div>
          <button onClick={() => setExpanded(e => !e)} className="p-1 text-slate-500 hover:text-slate-200 transition-colors shrink-0">
            <ChevronDown size={14} className={`transition-transform ${expanded ? 'rotate-180' : ''}`} />
          </button>
        </div>

        {/* Expanded detail */}
        {expanded && (
          <div className="mt-3 space-y-3 pl-6">
            {rec.rationale && (
              <div>
                <p className="text-xs text-slate-500 mb-0.5">Rationale</p>
                <p className="text-sm text-slate-300">{rec.rationale}</p>
              </div>
            )}
            {rec.business_impact && (
              <div>
                <p className="text-xs text-slate-500 mb-0.5">Business Impact</p>
                <p className="text-sm text-slate-300">{rec.business_impact}</p>
              </div>
            )}
            {rec.outcome_notes && (
              <div>
                <p className="text-xs text-slate-500 mb-0.5">Outcome</p>
                <p className="text-sm text-slate-300">{rec.outcome_notes}</p>
              </div>
            )}

            {/* Actions */}
            {nexts.length > 0 && (
              <div className="flex flex-wrap gap-2 pt-1">
                {nexts.map(next => (
                  <button
                    key={next}
                    onClick={() => {
                      if (next === 'completed') { setShowOutcome(true); return; }
                      onStatusChange(rec.id, next);
                    }}
                    className="text-xs px-3 py-1.5 rounded-lg border border-slate-600/60 hover:border-blue-500/50 hover:bg-blue-500/10 text-slate-300 hover:text-blue-300 transition-colors"
                  >
                    Mark {next.replace('_', ' ')}
                  </button>
                ))}
                {rec.status !== 'dismissed' && rec.status !== 'completed' && (
                  <button
                    onClick={() => setShowAssign(a => !a)}
                    className="text-xs px-3 py-1.5 rounded-lg border border-slate-600/60 hover:border-sky-500/50 hover:bg-sky-500/10 text-slate-300 hover:text-sky-300 transition-colors"
                  >
                    {rec.assigned_to ? 'Reassign' : 'Assign'}
                  </button>
                )}
              </div>
            )}

            {/* Assign inline */}
            {showAssign && (
              <div className="flex gap-2">
                <input
                  value={assignInput}
                  onChange={e => setAssignInput(e.target.value)}
                  placeholder="Name or email…"
                  className="flex-1 text-xs px-3 py-1.5 rounded-lg bg-slate-800 border border-slate-700 text-slate-200 placeholder-slate-600 focus:outline-none focus:border-blue-500/50"
                />
                <button
                  onClick={() => { onAssign(rec.id, assignInput); setShowAssign(false); setAssignInput(''); }}
                  className="text-xs px-3 py-1.5 bg-blue-600/80 hover:bg-blue-500 text-white rounded-lg transition-colors"
                >
                  Save
                </button>
              </div>
            )}

            {/* Outcome inline */}
            {showOutcome && (
              <div className="flex gap-2">
                <input
                  value={outcomeInput}
                  onChange={e => setOutcomeInput(e.target.value)}
                  placeholder="Outcome notes (optional)…"
                  className="flex-1 text-xs px-3 py-1.5 rounded-lg bg-slate-800 border border-slate-700 text-slate-200 placeholder-slate-600 focus:outline-none focus:border-emerald-500/50"
                />
                <button
                  onClick={() => { onStatusChange(rec.id, 'completed', { outcome_notes: outcomeInput || undefined }); setShowOutcome(false); }}
                  className="text-xs px-3 py-1.5 bg-emerald-600/80 hover:bg-emerald-500 text-white rounded-lg transition-colors"
                >
                  Complete
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// ── Create form ─────────────────────────────────────────────────────────────────

function CreateForm({ onCreated }: { onCreated: () => void }) {
  const [action, setAction] = useState('');
  const [rationale, setRationale] = useState('');
  const [priority, setPriority] = useState<RecPriority>('medium');
  const [impact, setImpact] = useState('');
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (!action.trim()) return;
    setSaving(true);
    try {
      await api.post('/recommendations', { action, rationale, priority, business_impact: impact, source: 'manual' });
      setAction(''); setRationale(''); setImpact(''); setPriority('medium');
      onCreated();
    } catch { /* ignore */ } finally { setSaving(false); }
  };

  return (
    <div className="p-4 bg-slate-800/60 border border-slate-700/60 rounded-xl space-y-3">
      <p className="text-xs text-slate-400 font-medium">New Recommendation</p>
      <input value={action} onChange={e => setAction(e.target.value)} placeholder="Action to take…" className="w-full text-sm px-3 py-2 rounded-lg bg-slate-900/60 border border-slate-700 text-slate-200 placeholder-slate-600 focus:outline-none focus:border-blue-500/50" />
      <textarea value={rationale} onChange={e => setRationale(e.target.value)} placeholder="Why this matters…" rows={2} className="w-full text-sm px-3 py-2 rounded-lg bg-slate-900/60 border border-slate-700 text-slate-200 placeholder-slate-600 focus:outline-none focus:border-blue-500/50 resize-none" />
      <input value={impact} onChange={e => setImpact(e.target.value)} placeholder="Expected business impact (optional)" className="w-full text-sm px-3 py-2 rounded-lg bg-slate-900/60 border border-slate-700 text-slate-200 placeholder-slate-600 focus:outline-none focus:border-blue-500/50" />
      <div className="flex items-center gap-2">
        <select value={priority} onChange={e => setPriority(e.target.value as RecPriority)} className="text-xs px-2 py-1.5 rounded-lg bg-slate-900 border border-slate-700 text-slate-300">
          <option value="high">High priority</option>
          <option value="medium">Medium priority</option>
          <option value="low">Low priority</option>
        </select>
        <button onClick={submit} disabled={!action.trim() || saving} className="ml-auto flex items-center gap-1.5 px-4 py-1.5 text-xs bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 text-white rounded-lg transition-colors">
          {saving ? <Loader2 size={12} className="animate-spin" /> : <PlusCircle size={12} />} Add
        </button>
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

export function RecommendationsCenter() {
  const [recs, setRecs] = useState<Recommendation[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<RecStatus | 'all'>('all');
  const [priorityFilter, setPriorityFilter] = useState<RecPriority | 'all'>('all');
  const [showCreate, setShowCreate] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchRecs = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ limit: '50' });
      if (statusFilter !== 'all') params.set('status', statusFilter);
      if (priorityFilter !== 'all') params.set('priority', priorityFilter);
      const data = await api.get<{ recommendations: Recommendation[] }>(`/recommendations?${params}`);
      setRecs(data.recommendations ?? []);
    } catch (e: any) {
      setError(e?.message ?? 'Failed to load');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { fetchRecs(); }, [statusFilter, priorityFilter]);

  const handleStatusChange = async (id: string, status: RecStatus, extra?: { dismissed_reason?: string; outcome_notes?: string }) => {
    try {
      await api.patch(`/recommendations/${id}/status`, { status, ...extra });
      await fetchRecs();
    } catch { /* ignore */ }
  };

  const handleAssign = async (id: string, assigned_to: string) => {
    try {
      await api.patch(`/recommendations/${id}/assign`, { assigned_to });
      await fetchRecs();
    } catch { /* ignore */ }
  };

  // Group by status for a Kanban-like overview in the header
  const counts = { new: 0, accepted: 0, in_progress: 0, completed: 0, dismissed: 0 };
  recs.forEach(r => { counts[r.status] = (counts[r.status] ?? 0) + 1; });

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Header */}
      <div className="px-6 py-5 border-b border-slate-700/60 shrink-0">
        <div className="flex items-center gap-3 mb-4">
          <div className="w-8 h-8 rounded-lg bg-emerald-500/15 flex items-center justify-center">
            <Lightbulb size={16} className="text-emerald-400" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-slate-100">Recommendations</h1>
            <p className="text-xs text-slate-400">Track AI-generated and manual action items</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button onClick={() => setShowCreate(c => !c)} className="flex items-center gap-1.5 px-3 py-1.5 text-xs bg-slate-700/60 hover:bg-slate-700 text-slate-300 border border-slate-600/60 rounded-lg transition-colors">
              <PlusCircle size={12} /> New
            </button>
            <button onClick={fetchRecs} className="p-2 text-slate-500 hover:text-slate-200 transition-colors">
              <RefreshCcw size={16} />
            </button>
          </div>
        </div>

        {/* Summary pills */}
        <div className="flex gap-2 mb-4 flex-wrap">
          {([['new', 'slate'], ['accepted', 'sky'], ['in_progress', 'blue'], ['completed', 'emerald'], ['dismissed', 'slate']] as [RecStatus, string][]).map(([s, color]) => (
            counts[s] > 0 && (
              <button
                key={s}
                onClick={() => setStatusFilter(statusFilter === s ? 'all' : s)}
                className={`text-xs px-2.5 py-1 rounded-full border transition-colors ${
                  statusFilter === s
                    ? `bg-${color}-500/20 border-${color}-500/50 text-${color}-300`
                    : 'bg-slate-800/60 border-slate-700/40 text-slate-400 hover:border-slate-500/60'
                }`}
              >
                {counts[s]} {s.replace('_', ' ')}
              </button>
            )
          ))}
        </div>

        {/* Priority filter */}
        <div className="flex items-center gap-2">
          <Filter size={12} className="text-slate-500" />
          {(['all', 'high', 'medium', 'low'] as const).map(p => (
            <button
              key={p}
              onClick={() => setPriorityFilter(p)}
              className={`text-xs px-2 py-1 rounded-lg transition-colors ${
                priorityFilter === p
                  ? 'bg-slate-700 text-slate-200'
                  : 'text-slate-500 hover:text-slate-300'
              }`}
            >
              {p === 'all' ? 'All priority' : p}
            </button>
          ))}
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
        {showCreate && (
          <CreateForm onCreated={() => { setShowCreate(false); fetchRecs(); }} />
        )}

        {error && <p className="text-xs text-red-400">{error}</p>}

        {loading ? (
          <div className="flex justify-center items-center h-32">
            <Loader2 size={20} className="animate-spin text-slate-500" />
          </div>
        ) : recs.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-48 text-center">
            <Lightbulb size={32} className="text-slate-700 mb-3" />
            <p className="text-slate-400 text-sm">No recommendations yet</p>
            <p className="text-slate-600 text-xs mt-1">Complete an investigation or add one manually</p>
          </div>
        ) : (
          recs.map(rec => (
            <RecCard
              key={rec.id}
              rec={rec}
              onStatusChange={handleStatusChange}
              onAssign={handleAssign}
            />
          ))
        )}
      </div>
    </div>
  );
}
