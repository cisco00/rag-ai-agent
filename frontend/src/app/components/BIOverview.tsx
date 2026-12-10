import { useState, useEffect, useRef, useCallback } from 'react';
import {
  Zap, AlertTriangle, CheckCircle, Database, FlaskConical, Lightbulb,
  RefreshCcw, ChevronRight, Loader2, Activity, Shield, ArrowUpRight,
  ArrowDownRight, Minus, LayoutGrid, Siren, Info,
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

interface Kpi {
  key: string;
  label: string;
  table: string;
  value: number;
  previous: number | null;
  change_pct: number | null;
  aggregation: 'total' | 'average';
  period_days: number;
  higher_is_better: boolean;
  spark: number[];
  as_of: string;
}

interface TopAnomaly {
  id: string;
  headline: string;
  severity: string;
  change_pct: number | null;
  explanation: string;
  recommended_action: string;
  seen: boolean;
  created_at: string;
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
  kpis?: Kpi[];
  top_anomaly?: TopAnomaly | null;
  insights: InsightSummary;
  investigations: InvestigationSummary;
  recommendations: RecommendationSummary;
}

const REFRESH_MS = 60_000;

// ── Helpers ───────────────────────────────────────────────────────────────────

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
const plain = new Intl.NumberFormat('en', { maximumFractionDigits: 2 });
const formatValue = (v: number) => (Math.abs(v) >= 10_000 ? compact.format(v) : plain.format(v));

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

const SEVERITY: Record<string, { label: string; cls: string }> = {
  high:   { label: 'High',   cls: 'text-red-500 bg-red-500/10 border-red-500/30' },
  medium: { label: 'Medium', cls: 'text-amber-500 bg-amber-500/10 border-amber-500/30' },
  low:    { label: 'Low',    cls: 'text-sky-500 bg-sky-500/10 border-sky-500/30' },
};

// Shared card styling — theme tokens so the page follows the Vela palette.
const CARD = 'bg-card border border-border rounded-xl';
const FOCUS = 'focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/60';

// ── Sub-components ─────────────────────────────────────────────────────────────

function HealthBadge({ status }: { status: BiHealth['status'] }) {
  const map: Record<string, { label: string; cls: string; Icon: any }> = {
    healthy:  { label: 'Healthy',  cls: 'text-emerald-500 bg-emerald-500/10 border-emerald-500/30', Icon: CheckCircle },
    warning:  { label: 'Warning',  cls: 'text-amber-500 bg-amber-500/10 border-amber-500/30',       Icon: AlertTriangle },
    critical: { label: 'Critical', cls: 'text-red-500 bg-red-500/10 border-red-500/30',             Icon: Siren },
    unknown:  { label: 'Unknown',  cls: 'text-muted-foreground bg-muted border-border',             Icon: Shield },
  };
  const { label, cls, Icon } = map[status] ?? map.unknown;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium ${cls}`}>
      <Icon size={12} aria-hidden /> {label}
    </span>
  );
}

function DbPill({ db }: { db: DbHealth }) {
  if (!db.connected) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-red-500/10 border border-red-500/30 text-red-500">
        <Database size={11} aria-hidden /> Database disconnected
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs bg-emerald-500/10 border border-emerald-500/30 text-emerald-500">
      <Database size={11} aria-hidden /> {db.latency_ms != null ? `${db.latency_ms}ms` : 'Connected'}
      {db.table_count != null && <span className="opacity-70">· {db.table_count} tables</span>}
    </span>
  );
}

/** Tiny dependency-free sparkline. */
function Sparkline({ values, good, label }: { values: number[]; good: boolean | null; label: string }) {
  if (values.length < 2) return null;
  const W = 120, H = 34, P = 2;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => {
    const x = P + (i / (values.length - 1)) * (W - P * 2);
    const y = H - P - ((v - min) / span) * (H - P * 2);
    return [x, y] as const;
  });
  const line = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${P},${H} ${line} ${W - P},${H}`;
  const color = good === null ? 'var(--primary)' : good ? '#10b981' : '#ef4444';
  const last = pts[pts.length - 1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-9" role="img" aria-label={label} preserveAspectRatio="none">
      <polygon points={area} fill={color} opacity="0.12" />
      <polyline points={line} fill="none" stroke={color} strokeWidth="1.8"
        strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <circle cx={last[0]} cy={last[1]} r="2.2" fill={color} />
    </svg>
  );
}

function TrendChip({ kpi }: { kpi: Kpi }) {
  const pct = kpi.change_pct;
  if (pct == null) {
    return <span className="text-xs text-muted-foreground">No prior period</span>;
  }
  const flat = Math.abs(pct) < 0.5;
  const up = pct > 0;
  const good = flat ? null : up === kpi.higher_is_better;
  const Icon = flat ? Minus : up ? ArrowUpRight : ArrowDownRight;
  const cls = good === null ? 'text-muted-foreground bg-muted'
    : good ? 'text-emerald-500 bg-emerald-500/10' : 'text-red-500 bg-red-500/10';
  const word = flat ? 'flat' : up ? 'up' : 'down';
  return (
    <span className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-xs font-semibold ${cls}`}>
      <Icon size={12} aria-hidden />
      {up ? '+' : ''}{pct.toFixed(1)}%
      <span className="sr-only"> {word} versus the previous {kpi.period_days} days{good === null ? '' : good ? ', favourable' : ', unfavourable'}</span>
    </span>
  );
}

function KpiTile({ kpi }: { kpi: Kpi }) {
  const pct = kpi.change_pct;
  const good = pct == null || Math.abs(pct) < 0.5 ? null : (pct > 0) === kpi.higher_is_better;
  return (
    <div className={`${CARD} p-4 flex flex-col gap-2 min-w-0`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm text-muted-foreground truncate">{kpi.label}</span>
        <TrendChip kpi={kpi} />
      </div>
      <div className="text-2xl font-bold text-foreground tabular-nums">{formatValue(kpi.value)}</div>
      <Sparkline values={kpi.spark} good={good}
        label={`${kpi.label} over the last ${kpi.spark.length} days with data`} />
      <p className="text-xs text-muted-foreground">
        {kpi.aggregation === 'average' ? 'Average' : 'Total'}, last {kpi.period_days} days with data
        {kpi.as_of ? ` · to ${kpi.as_of}` : ''}
      </p>
    </div>
  );
}

function StatTile({ label, value, sub, icon: Icon, color, onClick }: {
  label: string; value: number | string; sub?: string;
  icon: any; color: string; onClick: () => void;
}) {
  return (
    <button onClick={onClick}
      className={`${CARD} ${FOCUS} flex flex-col gap-2 p-4 text-left w-full hover:bg-accent/10 transition-colors`}>
      <div className="flex items-center justify-between">
        <span className="text-sm text-muted-foreground">{label}</span>
        <div className={`w-8 h-8 rounded-lg ${color} flex items-center justify-center`}>
          <Icon size={15} className="text-white" aria-hidden />
        </div>
      </div>
      <div>
        <span className="text-2xl font-bold text-foreground tabular-nums">{value}</span>
        {sub && <p className="text-xs text-muted-foreground mt-0.5">{sub}</p>}
      </div>
    </button>
  );
}

function PanelHeader({ icon: Icon, title, extra, onViewAll }: {
  icon: any; title: string; extra?: React.ReactNode; onViewAll: () => void;
}) {
  return (
    <div className="flex items-center justify-between px-4 py-3 border-b border-border">
      <span className="text-sm font-semibold text-foreground flex items-center gap-2">
        <Icon size={14} aria-hidden /> {title} {extra}
      </span>
      <button onClick={onViewAll} className={`text-xs text-primary hover:underline flex items-center gap-0.5 rounded ${FOCUS}`}>
        View all <ChevronRight size={12} aria-hidden />
      </button>
    </div>
  );
}

const ROW = `w-full px-4 py-3 text-left hover:bg-accent/10 transition-colors ${FOCUS}`;

// ── Main component ─────────────────────────────────────────────────────────────

interface BIOverviewProps {
  onNavigate: (view: string) => void;
}

export function BIOverview({ onNavigate }: BIOverviewProps) {
  const [data, setData] = useState<BiOverviewData | null>(null);
  const [loading, setLoading] = useState(true);          // first load only
  const [refreshing, setRefreshing] = useState(false);   // in-place refresh
  const [error, setError] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [, setTick] = useState(0);                       // re-render "x min ago"
  const hasData = useRef(false);

  const fetchData = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true);
    try {
      const res = await api.get<BiOverviewData>('/bi-overview');
      setData(res);
      hasData.current = true;
      setError(null);
    } catch (e: any) {
      // Keep showing the last good data; just flag that it is stale.
      setError(e?.message ?? 'Could not load overview');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  // Keep the page live without a manual refresh (only while the tab is visible).
  useEffect(() => {
    const id = setInterval(() => {
      if (document.visibilityState === 'visible') fetchData(true);
      else setTick(t => t + 1);
    }, REFRESH_MS);
    const onVisible = () => { if (document.visibilityState === 'visible' && hasData.current) fetchData(true); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', onVisible); };
  }, [fetchData]);

  // Tick every 30s so "Updated 2m ago" stays truthful.
  useEffect(() => {
    const id = setInterval(() => setTick(t => t + 1), 30_000);
    return () => clearInterval(id);
  }, []);

  const launchInvestigation = async (text: string) => {
    const q = text.trim();
    if (!q || launching) return;
    setLaunching(true);
    setLaunchError(null);
    try {
      await api.post('/investigations', { question: q, async_mode: true });
      setQuestion('');
      onNavigate('investigations');
    } catch (e: any) {
      setLaunchError(e?.message ?? 'Could not start the investigation. Check that an AI provider is configured.');
    } finally {
      setLaunching(false);
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center items-center h-full" role="status" aria-label="Loading overview">
        <Loader2 size={24} className="animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="flex flex-col items-center justify-center h-full gap-3" role="alert">
        <AlertTriangle size={24} className="text-amber-500" />
        <p className="text-sm text-muted-foreground">{error ?? 'No data'}</p>
        <button onClick={() => fetchData()} className={`text-sm text-primary hover:underline rounded ${FOCUS}`}>Retry</button>
      </div>
    );
  }

  const { health, insights, investigations, recommendations } = data;
  const kpis = data.kpis ?? [];
  const top = data.top_anomaly ?? null;
  const sev = SEVERITY[(top?.severity ?? 'low').toLowerCase()] ?? SEVERITY.low;

  return (
    <div className="flex flex-col h-full overflow-y-auto">
      <div className="max-w-6xl mx-auto w-full px-4 sm:px-6 py-6 space-y-6">

        {/* Header */}
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div>
            <h1 className="text-2xl font-bold text-foreground">BI Overview</h1>
            <p className="text-sm text-muted-foreground mt-0.5">
              Your AI analytics command centre · updated {relativeTime(data.generated_at)}
            </p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <DbPill db={health.database} />
            <HealthBadge status={health.status} />
            <button onClick={() => onNavigate('boards')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-foreground border border-border rounded-lg hover:bg-accent/10 ${FOCUS}`}>
              <LayoutGrid size={13} aria-hidden /> Dashboards
            </button>
            <button onClick={() => fetchData(true)} disabled={refreshing}
              className={`p-2 text-muted-foreground hover:text-foreground rounded-lg ${FOCUS}`}
              aria-label="Refresh overview" title="Refresh">
              <RefreshCcw size={16} className={refreshing ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {error && (
          <div role="alert" className="flex items-center gap-2 px-4 py-2.5 text-sm rounded-xl border border-amber-500/30 bg-amber-500/10 text-amber-600">
            <AlertTriangle size={14} aria-hidden />
            Couldn't refresh — showing the last data we have. ({error})
            <button onClick={() => fetchData(true)} className="ml-auto underline">Retry</button>
          </div>
        )}

        {/* Top anomaly */}
        {top && (
          <section aria-label="Top anomaly" className={`${CARD} p-4 sm:p-5 border-l-4`}
            style={{ borderLeftColor: top.severity === 'high' ? '#ef4444' : top.severity === 'medium' ? '#f59e0b' : '#0ea5e9' }}>
            <div className="flex items-start gap-3 flex-wrap sm:flex-nowrap">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap mb-1">
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-xs font-semibold ${sev.cls}`}>
                    <AlertTriangle size={11} aria-hidden /> {sev.label} severity
                  </span>
                  {!top.seen && <span className="text-xs text-primary font-medium">● New</span>}
                  <span className="text-xs text-muted-foreground">{relativeTime(top.created_at)}</span>
                </div>
                <h2 className="text-base sm:text-lg font-semibold text-foreground">
                  {top.change_pct != null && (
                    <span className={top.change_pct > 0 ? 'text-emerald-500' : 'text-red-500'}>
                      {top.change_pct > 0 ? '+' : ''}{top.change_pct.toFixed(1)}%{' '}
                    </span>
                  )}
                  {top.headline}
                </h2>
                {top.explanation && (
                  <p className="text-sm text-muted-foreground mt-1 line-clamp-2">{top.explanation}</p>
                )}
              </div>
              <div className="flex gap-2 shrink-0">
                <button onClick={() => launchInvestigation(`Investigate this anomaly and explain the root cause: ${top.headline}`)}
                  disabled={launching}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-sm font-medium bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 ${FOCUS}`}>
                  {launching ? <Loader2 size={14} className="animate-spin" /> : <FlaskConical size={14} aria-hidden />}
                  Investigate this
                </button>
                <button onClick={() => onNavigate('insights')}
                  className={`px-3.5 py-2 text-sm font-medium text-foreground border border-border rounded-lg hover:bg-accent/10 ${FOCUS}`}>
                  View insights
                </button>
              </div>
            </div>
          </section>
        )}

        {/* Headline KPIs */}
        <section aria-label="Key metrics">
          {kpis.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {kpis.map(k => <KpiTile key={k.key} kpi={k} />)}
            </div>
          ) : (
            <div className={`${CARD} p-4 flex items-start gap-3`}>
              <Info size={16} className="text-muted-foreground mt-0.5 shrink-0" aria-hidden />
              <div className="text-sm">
                {health.database.connected ? (
                  <p className="text-muted-foreground">
                    No trend metrics yet. KPIs appear automatically when a table has a date column and a
                    numeric column such as revenue, orders or users.
                  </p>
                ) : (
                  <p className="text-muted-foreground">
                    Connect a database to see your key metrics here.{' '}
                    <button onClick={() => onNavigate('database')} className="text-primary underline">Connect a database</button>
                  </p>
                )}
              </div>
            </div>
          )}
        </section>

        {/* Quick investigate */}
        <div className="p-4 bg-primary/5 border border-primary/20 rounded-xl">
          <label htmlFor="bi-question" className="text-sm text-primary font-medium mb-2 flex items-center gap-1.5">
            <Zap size={14} aria-hidden /> Ask an AI question
          </label>
          <form className="flex gap-2" onSubmit={e => { e.preventDefault(); launchInvestigation(question); }}>
            <input
              id="bi-question"
              value={question}
              onChange={e => { setQuestion(e.target.value); if (launchError) setLaunchError(null); }}
              placeholder="Why did churn increase? What drove last week's revenue drop?"
              className={`flex-1 min-w-0 px-4 py-2.5 text-sm bg-background border border-border rounded-xl text-foreground placeholder:text-muted-foreground ${FOCUS}`}
            />
            <button type="submit" disabled={!question.trim() || launching}
              className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium bg-primary text-primary-foreground disabled:opacity-50 rounded-xl shrink-0 ${FOCUS}`}>
              {launching ? <Loader2 size={14} className="animate-spin" /> : <FlaskConical size={14} aria-hidden />}
              Investigate
            </button>
          </form>
          {launchError && (
            <p role="alert" className="mt-2 text-sm text-red-500 flex items-center gap-1.5">
              <AlertTriangle size={13} aria-hidden /> {launchError}
            </p>
          )}
        </div>

        {/* Activity tiles */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <StatTile label="Anomalies Detected" value={insights.total}
            sub={insights.unseen > 0 ? `${insights.unseen} unseen` : 'All reviewed'}
            icon={AlertTriangle} color="bg-amber-500" onClick={() => onNavigate('insights')} />
          <StatTile label="Investigations" value={investigations.total}
            sub={investigations.active > 0 ? `${investigations.active} running` : 'None active'}
            icon={FlaskConical} color="bg-blue-500" onClick={() => onNavigate('investigations')} />
          <StatTile label="Open Actions" value={recommendations.open}
            sub={recommendations.priority_counts.high
              ? `${recommendations.priority_counts.high} high priority` : 'Awaiting decision'}
            icon={Lightbulb} color="bg-emerald-500" onClick={() => onNavigate('recommendations')} />
        </div>

        {/* Two-column panels */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">

          <div className={`${CARD} overflow-hidden`}>
            <PanelHeader icon={Activity} title="Recent Anomalies" onViewAll={() => onNavigate('insights')}
              extra={(['high', 'medium', 'low'] as const).map(s => {
                const n = insights.severity_counts[s] ?? 0;
                return n ? <span key={s} className={`text-xs font-normal px-1.5 py-0.5 rounded border ${SEVERITY[s].cls}`}>{n} {s}</span> : null;
              })} />
            <div className="divide-y divide-border">
              {insights.recent.length === 0 ? (
                <p className="px-4 py-8 text-sm text-muted-foreground text-center">No anomalies detected</p>
              ) : insights.recent.map(ins => {
                const s = SEVERITY[ins.severity?.toLowerCase()] ?? SEVERITY.low;
                return (
                  <button key={ins.id} onClick={() => onNavigate('insights')} className={ROW}>
                    <div className="flex items-start gap-2.5">
                      {ins.change_pct != null && (
                        <span className={`text-sm font-bold mt-0.5 shrink-0 tabular-nums ${ins.change_pct > 0 ? 'text-emerald-500' : 'text-red-500'}`}>
                          {ins.change_pct > 0 ? '+' : ''}{ins.change_pct.toFixed(1)}%
                        </span>
                      )}
                      <div className="min-w-0">
                        <p className="text-sm text-foreground truncate">{ins.headline}</p>
                        <div className="flex items-center gap-2 mt-1">
                          <span className={`text-xs px-1.5 py-0.5 rounded border ${s.cls}`}>{s.label}</span>
                          {!ins.seen && <span className="text-xs text-primary">● new</span>}
                          <span className="text-xs text-muted-foreground">{relativeTime(ins.created_at)}</span>
                        </div>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className={`${CARD} overflow-hidden`}>
            <PanelHeader icon={FlaskConical} title="Investigations" onViewAll={() => onNavigate('investigations')}
              extra={investigations.active > 0 ? (
                <span className="text-xs font-normal text-blue-500 bg-blue-500/10 px-1.5 py-0.5 rounded-full border border-blue-500/30">
                  {investigations.active} active
                </span>
              ) : null} />
            <div className="divide-y divide-border">
              {investigations.recent.length === 0 ? (
                <p className="px-4 py-8 text-sm text-muted-foreground text-center">No investigations yet — ask a question above.</p>
              ) : investigations.recent.map(inv => (
                <button key={inv.id} onClick={() => onNavigate('investigations')} className={ROW}>
                  <p className="text-sm text-foreground truncate">{inv.headline ?? inv.question}</p>
                  <div className="flex items-center gap-2 mt-1">
                    <span className={`text-xs font-medium ${
                      inv.status === 'completed' ? 'text-emerald-500'
                      : inv.status === 'running' || inv.status === 'queued' ? 'text-blue-500'
                      : inv.status === 'failed' ? 'text-red-500' : 'text-muted-foreground'
                    }`}>{inv.status}</span>
                    {inv.step_count != null && <span className="text-xs text-muted-foreground">{inv.step_count} steps</span>}
                    <span className="text-xs text-muted-foreground">{relativeTime(inv.created_at)}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Open recommendations */}
        {recommendations.recent_open.length > 0 && (
          <div className={`${CARD} overflow-hidden`}>
            <PanelHeader icon={Lightbulb} title="Open Recommendations" onViewAll={() => onNavigate('recommendations')}
              extra={<span className="text-xs font-normal text-muted-foreground">({recommendations.open} total)</span>} />
            <div className="divide-y divide-border">
              {recommendations.recent_open.map(r => (
                <button key={r.id} onClick={() => onNavigate('recommendations')} className={`${ROW} flex items-center gap-3`}>
                  <span className={`text-xs px-1.5 py-0.5 rounded border shrink-0 ${
                    r.priority === 'high' ? SEVERITY.high.cls : r.priority === 'medium' ? SEVERITY.medium.cls
                    : 'text-muted-foreground bg-muted border-border'}`}>{r.priority}</span>
                  <p className="text-sm text-foreground flex-1 min-w-0 truncate">{r.action}</p>
                  <ChevronRight size={14} className="text-muted-foreground shrink-0" aria-hidden />
                </button>
              ))}
            </div>
          </div>
        )}

      </div>
    </div>
  );
}
