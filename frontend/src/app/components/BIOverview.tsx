import { useState, useEffect } from 'react';
import {
  Zap, AlertTriangle, CheckCircle, Database,
  FlaskConical, Lightbulb, BarChart2, RefreshCcw, ChevronRight,
  Loader2, Activity, Shield,
} from 'lucide-react';
import { api } from '../../lib/api';

// ── Types matching /bi-overview response ──────────────────────────────────────

interface DbHealth {
  connected: boolean;
  latency_ms?: number | null;
  table_count?: number;
  error?: string;
}

interface BiHealth {
  status: 'healthy' | 'warning' | 'critical' | 'unknown';
  database: DbHealth;
}

interface InsightSummary {
  total: number;
  unseen: number;
  severity_counts: { high?: number; medium?: number; low?: number };
  recent: {
    id: string; headline: string; severity: string;
    change_pct?: number; seen: number; created_at: string;
  }[];
}

interface InvestigationSummary {
  total: number;
  active: number;
  status_counts: Record<string, number>;
  recent: {
    id: string; question: string; headline?: string;
    status: string; confidence?: string; step_count?: number; created_at: string;
  }[];
}

interface RecommendationSummary {
  total: number;
  open: number;
  status_counts: Record<string, number>;
  priority_counts: Record<string, number>;
  recent_open: {
    id: string; action: string; priority: string; status: string; created_at: string;
  }[];
}

interface BiOverviewData {
  generated_at: string;
  health: BiHealth;
  insights: InsightSummary;
  investigations: InvestigationSummary;
  recommendations: RecommendationSummary;
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const severityColor = (s: string) =>
  s === 'high' ? 'text-red-400' : s === 'medium' ? 'text-amber-400' : 'text-blue-400';

const relativeTime = (iso: string) => {
  if (!iso) return '';
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
};

// ── Sub-components ─────────────────────────────────────────────────────────────

function HealthBadge({ status }: { status: BiHealth['status'] }) {
  const map: Record<string, { label: string; cls: string; Icon: any }> = {
    healthy:  { label: 'Healthy',  cls: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30', Icon: CheckCircle },
    warning:  { label: 'Warning',  cls: 'text-amber-400  bg-amber-500/10  border-amber-500/30',  Icon: AlertTriangle },
    critical: { label: 'Critical', cls: 'text-red-400    bg-red-500/10    border-red-500/30',    Icon: AlertTriangle },
    unknown:  { label: 'Unknown',  cls: 'text-slate-400  bg-slate-700/40  border-slate-600/40',  Icon: Shield },
  };
  const { label, cls, Icon } = map[status] ?? map.unknown;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium ${cls}`}>
      <Icon size={11} /> {label}
    </span>
  );
}

function DbPill({ db }: { db: DbHealth }) {
  if (!db.connected) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2 py-1 rounded-full text-xs bg-red-500/10 border border-red-500/30 text-red-400">
        <Database size={10} /> Disconnected
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 px-2 py-1 rounded-full text-xs bg-emerald-500/10 border border-emerald-500/30 text-emerald-400">
      <Database size={10} /> {db.latency_ms != null ? `${db.latency_ms}ms` : 'Connected'}
      {db.table_count != null && <span className="text-emerald-600"> · {db.table_count} tables</span>}
    </span>
  );
}

function StatTile({ label, value, sub, icon: Icon, color, onClick }: {
  label: string; value: number | string; sub?: string;
  icon: any; color: string; onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`flex flex-col gap-2 p-4 rounded-xl border border-slate-700/60 bg-slate-800/40 transition-colors text-left w-full ${onClick ? 'hover:bg-slate-800/70 cursor-pointer' : 'cursor-default'}`}
    >
      <div className="flex items-center justify-between">
        <span className="text-xs text-slate-500">{label}</span>
        <div className={`w-7 h-7 rounded-lg ${color} flex items-center justify-center`}>
          <Icon size={14} className="text-white/80" />
        </div>
      </div>
      <div>
        <span className="text-2xl font-bold text-slate-100">{value}</span>
        {sub && <p className="text-xs text-slate-500 mt-0.5">{sub}</p>}
      </div>
    </button>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

interface BIOverviewProps {
  onNavigate: (view: string) => void;
}

export function BIOverview({ onNavigate }: BIOverviewProps) {
  const [data, setData] = useState<BiOverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [launching, setLaunching] = useState(false);
  const [generatedAt, setGeneratedAt] = useState('');

  const fetchData = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<BiOverviewData>('/bi-overview');
      setData(res);
      setGeneratedAt(res.generated_at);
    } catch (e: any) {
      setError(e?.message ?? 'Could not load overview');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { fetchData(); }, []);

  const launchInvestigation = async () => {
    if (!question.trim() || launching) return;
    setLaunching(true);
    try {
      await api.post('/investigations', { question: question.trim(), async_mode: true });
      setQuestion('');
      onNavigate('investigations');
    } catch { /* ignore */ } finally { setLaunching(false); }
  };

  if (loading) {
    return (
      <div className="flex justify-center items-center h-full">
        <Loader2 size={24} className="animate-spin text-slate-500" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex flex-col items-center justify-center h-full gap-3">
        <AlertTriangle size={24} className="text-amber-400" />
        <p className="text-sm text-slate-400">{error ?? 'No data'}</p>
        <button onClick={fetchData} className="text-xs text-blue-400 hover:underline">Retry</button>
      </div>
    );
  }

  const { health, insights, investigations, recommendations } = data;

  return (
    <div className="flex flex-col h-full overflow-y-auto">
      <div className="max-w-5xl mx-auto w-full px-6 py-6 space-y-6">

        {/* Header */}
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-100">BI Overview</h1>
            <p className="text-xs text-slate-500 mt-0.5">Your AI analytics command centre</p>
          </div>
          <div className="flex items-center gap-3 flex-wrap">
            <DbPill db={health.database} />
            <HealthBadge status={health.status} />
            <button onClick={fetchData} className="p-2 text-slate-500 hover:text-slate-200 transition-colors" title="Refresh">
              <RefreshCcw size={16} />
            </button>
          </div>
        </div>

        {generatedAt && (
          <p className="text-xs text-slate-600 -mt-4">Last updated {relativeTime(generatedAt)}</p>
        )}

        {/* Quick investigate */}
        <div className="p-4 bg-gradient-to-r from-blue-500/10 to-indigo-500/10 border border-blue-500/20 rounded-xl">
          <p className="text-xs text-blue-400 font-medium mb-2 flex items-center gap-1.5">
            <Zap size={12} /> Ask an AI question
          </p>
          <div className="flex gap-2">
            <input
              value={question}
              onChange={e => setQuestion(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && launchInvestigation()}
              placeholder="Why did churn increase? What drove last week's revenue drop?"
              className="flex-1 px-4 py-2.5 text-sm bg-slate-900/60 border border-slate-700/60 rounded-xl text-slate-200 placeholder-slate-500 focus:outline-none focus:border-blue-500/50 focus:ring-1 focus:ring-blue-500/20"
            />
            <button
              onClick={launchInvestigation}
              disabled={!question.trim() || launching}
              className="flex items-center gap-2 px-4 py-2.5 text-sm font-medium bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 text-white rounded-xl transition-colors shrink-0"
            >
              {launching ? <Loader2 size={14} className="animate-spin" /> : <FlaskConical size={14} />}
              Investigate
            </button>
          </div>
        </div>

        {/* Stat tiles */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <StatTile
            label="Anomalies Detected"
            value={insights.total}
            sub={insights.unseen > 0 ? `${insights.unseen} unseen` : 'All reviewed'}
            icon={AlertTriangle}
            color="bg-amber-500/80"
            onClick={() => onNavigate('insights')}
          />
          <StatTile
            label="Investigations"
            value={investigations.total}
            sub={investigations.active > 0 ? `${investigations.active} running` : 'None active'}
            icon={FlaskConical}
            color="bg-blue-500/80"
            onClick={() => onNavigate('investigations')}
          />
          <StatTile
            label="Open Actions"
            value={recommendations.open}
            sub={recommendations.priority_counts.high
              ? `${recommendations.priority_counts.high} high priority`
              : 'Awaiting decision'}
            icon={Lightbulb}
            color="bg-emerald-500/80"
            onClick={() => onNavigate('recommendations')}
          />
          <StatTile
            label="Dashboards"
            value="→"
            sub="View all boards"
            icon={BarChart2}
            color="bg-purple-500/80"
            onClick={() => onNavigate('boards')}
          />
        </div>

        {/* Severity bar */}
        {(insights.severity_counts.high || insights.severity_counts.medium || insights.severity_counts.low) ? (
          <div className="flex items-center gap-4 px-4 py-3 bg-slate-800/40 border border-slate-700/40 rounded-xl">
            <span className="text-xs text-slate-500 shrink-0">Anomaly severity</span>
            <div className="flex gap-3">
              {(['high', 'medium', 'low'] as const).map(s => {
                const count = insights.severity_counts[s] ?? 0;
                if (!count) return null;
                return (
                  <span key={s} className={`text-xs ${severityColor(s)}`}>
                    {count} {s}
                  </span>
                );
              })}
            </div>
          </div>
        ) : null}

        {/* Two-column panels */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">

          {/* Recent anomalies */}
          <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-700/40">
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                <Activity size={12} /> Recent Anomalies
              </span>
              <button onClick={() => onNavigate('insights')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">
                View all <ChevronRight size={11} />
              </button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {insights.recent.length === 0 ? (
                <p className="px-4 py-6 text-xs text-slate-600 text-center">No anomalies detected</p>
              ) : insights.recent.map(ins => (
                <div key={ins.id} className="px-4 py-3">
                  <div className="flex items-start gap-2">
                    {ins.change_pct != null && (
                      <span className={`text-xs font-bold mt-0.5 shrink-0 ${ins.change_pct > 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                        {ins.change_pct > 0 ? '+' : ''}{ins.change_pct.toFixed(1)}%
                      </span>
                    )}
                    <div className="min-w-0">
                      <p className="text-xs text-slate-200 truncate">{ins.headline}</p>
                      <div className="flex items-center gap-2 mt-0.5">
                        <span className={`text-xs ${severityColor(ins.severity)}`}>{ins.severity}</span>
                        {!ins.seen && <span className="text-xs text-blue-400">● new</span>}
                        <span className="text-xs text-slate-600">{relativeTime(ins.created_at)}</span>
                      </div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Recent investigations */}
          <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-700/40">
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                <FlaskConical size={12} /> Investigations
                {investigations.active > 0 && (
                  <span className="ml-1 text-xs text-blue-400 bg-blue-500/15 px-1.5 py-0.5 rounded-full border border-blue-500/30">
                    {investigations.active} active
                  </span>
                )}
              </span>
              <button onClick={() => onNavigate('investigations')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">
                View all <ChevronRight size={11} />
              </button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {investigations.recent.length === 0 ? (
                <p className="px-4 py-6 text-xs text-slate-600 text-center">No investigations yet</p>
              ) : investigations.recent.map(inv => (
                <button
                  key={inv.id}
                  onClick={() => onNavigate('investigations')}
                  className="w-full px-4 py-3 text-left hover:bg-slate-700/20 transition-colors"
                >
                  <p className="text-xs text-slate-200 truncate">{inv.headline ?? inv.question}</p>
                  <div className="flex items-center gap-2 mt-0.5">
                    <span className={`text-xs ${
                      inv.status === 'completed' ? 'text-emerald-400'
                      : inv.status === 'running' ? 'text-blue-400'
                      : inv.status === 'failed' ? 'text-red-400'
                      : 'text-slate-500'
                    }`}>{inv.status}</span>
                    {inv.step_count != null && <span className="text-xs text-slate-600">{inv.step_count} steps</span>}
                    <span className="text-xs text-slate-600">{relativeTime(inv.created_at)}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Open recommendations */}
        {recommendations.recent_open.length > 0 && (
          <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-700/40">
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                <Lightbulb size={12} /> Open Recommendations
                <span className="ml-1 text-xs text-slate-500">({recommendations.open} total)</span>
              </span>
              <button onClick={() => onNavigate('recommendations')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">
                View all <ChevronRight size={11} />
              </button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {recommendations.recent_open.map(r => (
                <button
                  key={r.id}
                  onClick={() => onNavigate('recommendations')}
                  className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-slate-700/20 transition-colors"
                >
                  <span className={`text-xs px-1.5 py-0.5 rounded border shrink-0 ${
                    r.priority === 'high' ? 'text-red-400 bg-red-500/10 border-red-500/30'
                    : r.priority === 'medium' ? 'text-amber-400 bg-amber-500/10 border-amber-500/30'
                    : 'text-slate-400 bg-slate-700/40 border-slate-600/40'
                  }`}>{r.priority}</span>
                  <p className="text-xs text-slate-200 flex-1 min-w-0 truncate">{r.action}</p>
                  <ChevronRight size={12} className="text-slate-600 shrink-0" />
                </button>
              ))}
            </div>
          </div>
        )}

      </div>
    </div>
  );
}
