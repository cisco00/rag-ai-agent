import React, { useState, useEffect } from 'react';
import {
  Zap, AlertTriangle, CheckCircle,
  FlaskConical, Lightbulb, BarChart2, RefreshCcw, ChevronRight,
  Loader2, Activity,
} from 'lucide-react';
import { api } from '../../lib/api';

// ── Types ─────────────────────────────────────────────────────────────────────

interface OrgHealth {
  status: 'healthy' | 'warning' | 'critical';
  db_connected: boolean;
  insight_count: number;
  unseen_insights: number;
  active_investigations: number;
  open_recommendations: number;
}

interface RecentInsight {
  id: string;
  headline: string;
  severity: 'high' | 'medium' | 'low';
  change_pct: number;
  created_at: string;
}

interface RecentInvestigation {
  id: string;
  question: string;
  headline?: string;
  status: string;
  confidence?: string;
  created_at: string;
}

interface OpenRec {
  id: string;
  action: string;
  priority: 'high' | 'medium' | 'low';
  status: string;
}

interface OverviewData {
  health: OrgHealth;
  recent_insights: RecentInsight[];
  recent_investigations: RecentInvestigation[];
  open_recommendations: OpenRec[];
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const severityColor = (s: string) =>
  s === 'high' ? 'text-red-400' : s === 'medium' ? 'text-amber-400' : 'text-blue-400';

const relativeTime = (iso: string) => {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return `${Math.floor(hrs / 24)}d ago`;
};

// ── Stat tile ─────────────────────────────────────────────────────────────────

function StatTile({ label, value, sub, icon: Icon, color, onClick }: {
  label: string; value: number | string; sub?: string;
  icon: React.ElementType; color: string; onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`flex flex-col gap-2 p-4 rounded-xl border border-slate-700/60 bg-slate-800/40 hover:bg-slate-800/70 transition-colors text-left w-full ${onClick ? 'cursor-pointer' : 'cursor-default'}`}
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

// ── Health badge ───────────────────────────────────────────────────────────────

function HealthBadge({ status }: { status: OrgHealth['status'] }) {
  const map = {
    healthy: { label: 'Healthy', cls: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/30', Icon: CheckCircle },
    warning: { label: 'Warning', cls: 'text-amber-400 bg-amber-500/10 border-amber-500/30', Icon: AlertTriangle },
    critical: { label: 'Critical', cls: 'text-red-400 bg-red-500/10 border-red-500/30', Icon: AlertTriangle },
  };
  const { label, cls, Icon } = map[status] ?? map.warning;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium ${cls}`}>
      <Icon size={11} /> {label}
    </span>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

interface BIOverviewProps {
  onNavigate: (view: string) => void;
}

export function BIOverview({ onNavigate }: BIOverviewProps) {
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [question, setQuestion] = useState('');
  const [launching, setLaunching] = useState(false);

  const fetchData = async () => {
    setLoading(true);
    setError(null);
    try {
      // Fetch in parallel — degrade gracefully if any endpoint fails
      const [insightsRes, investigationsRes, recsRes] = await Promise.allSettled([
        api.get<{ insights: RecentInsight[]; unseen_count?: number }>('/insights?limit=5'),
        api.get<{ investigations: RecentInvestigation[] }>('/investigations?limit=5'),
        api.get<{ recommendations: OpenRec[]; total?: number }>('/recommendations?status=new&limit=5'),
      ]);

      const insights = insightsRes.status === 'fulfilled' ? insightsRes.value : { insights: [], unseen_count: 0 };
      const investigations = investigationsRes.status === 'fulfilled' ? investigationsRes.value : { investigations: [] };
      const recs = recsRes.status === 'fulfilled' ? recsRes.value : { recommendations: [], total: 0 };

      const activeInv = (investigations.investigations ?? []).filter(
        (i: RecentInvestigation) => i.status === 'running' || i.status === 'queued'
      ).length;

      const severity = (insights.insights ?? []).some((i: RecentInsight) => i.severity === 'high' && !('seen' in i))
        ? 'warning' : 'healthy';

      setData({
        health: {
          status: (recs.recommendations ?? []).some((r: OpenRec) => r.priority === 'high') ? 'warning' : severity,
          db_connected: true,
          insight_count: (insights.insights ?? []).length,
          unseen_insights: insights.unseen_count ?? 0,
          active_investigations: activeInv,
          open_recommendations: (recs as any).total ?? (recs.recommendations ?? []).length,
        },
        recent_insights: (insights.insights ?? []).slice(0, 4),
        recent_investigations: (investigations.investigations ?? []).slice(0, 4),
        open_recommendations: (recs.recommendations ?? []).slice(0, 4),
      });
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

  return (
    <div className="flex flex-col h-full overflow-y-auto">
      <div className="max-w-5xl mx-auto w-full px-6 py-6 space-y-6">

        {/* Header */}
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-xl font-bold text-slate-100">BI Overview</h1>
            <p className="text-xs text-slate-500 mt-0.5">Your AI analytics command centre</p>
          </div>
          <div className="flex items-center gap-3">
            <HealthBadge status={data.health.status} />
            <button onClick={fetchData} className="p-2 text-slate-500 hover:text-slate-200 transition-colors">
              <RefreshCcw size={16} />
            </button>
          </div>
        </div>

        {/* Quick investigate */}
        <div className="p-4 bg-gradient-to-r from-blue-500/10 to-indigo-500/10 border border-blue-500/20 rounded-xl">
          <p className="text-xs text-blue-400 font-medium mb-2 flex items-center gap-1.5"><Zap size={12} /> Ask an AI question</p>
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
            value={data.health.insight_count}
            sub={data.health.unseen_insights > 0 ? `${data.health.unseen_insights} unseen` : 'All reviewed'}
            icon={AlertTriangle}
            color="bg-amber-500/80"
            onClick={() => onNavigate('insights')}
          />
          <StatTile
            label="Investigations"
            value={data.recent_investigations.length}
            sub={data.health.active_investigations > 0 ? `${data.health.active_investigations} active` : 'None running'}
            icon={FlaskConical}
            color="bg-blue-500/80"
            onClick={() => onNavigate('investigations')}
          />
          <StatTile
            label="Open Actions"
            value={data.health.open_recommendations}
            sub="Awaiting decision"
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

        {/* Two-column panels */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">

          {/* Recent anomalies */}
          <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-700/40">
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5"><Activity size={12} /> Recent Anomalies</span>
              <button onClick={() => onNavigate('insights')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">View all <ChevronRight size={11} /></button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {data.recent_insights.length === 0 ? (
                <p className="px-4 py-6 text-xs text-slate-600 text-center">No anomalies detected</p>
              ) : data.recent_insights.map(ins => (
                <div key={ins.id} className="px-4 py-3">
                  <div className="flex items-start gap-2">
                    <span className={`text-xs font-bold mt-0.5 shrink-0 ${ins.change_pct > 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                      {ins.change_pct > 0 ? '+' : ''}{ins.change_pct?.toFixed(1)}%
                    </span>
                    <div className="min-w-0">
                      <p className="text-xs text-slate-200 truncate">{ins.headline}</p>
                      <div className="flex items-center gap-2 mt-0.5">
                        <span className={`text-xs ${severityColor(ins.severity)}`}>{ins.severity}</span>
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
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5"><FlaskConical size={12} /> Investigations</span>
              <button onClick={() => onNavigate('investigations')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">View all <ChevronRight size={11} /></button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {data.recent_investigations.length === 0 ? (
                <p className="px-4 py-6 text-xs text-slate-600 text-center">No investigations yet</p>
              ) : data.recent_investigations.map(inv => (
                <button
                  key={inv.id}
                  onClick={() => onNavigate('investigations')}
                  className="w-full px-4 py-3 text-left hover:bg-slate-700/20 transition-colors"
                >
                  <p className="text-xs text-slate-200 truncate">{inv.headline ?? inv.question}</p>
                  <div className="flex items-center gap-2 mt-0.5">
                    <span className={`text-xs ${inv.status === 'completed' ? 'text-emerald-400' : inv.status === 'running' ? 'text-blue-400' : 'text-slate-500'}`}>{inv.status}</span>
                    <span className="text-xs text-slate-600">{relativeTime(inv.created_at)}</span>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Open recommendations */}
        {data.open_recommendations.length > 0 && (
          <div className="bg-slate-800/40 border border-slate-700/60 rounded-xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-700/40">
              <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5"><Lightbulb size={12} /> Open Recommendations</span>
              <button onClick={() => onNavigate('recommendations')} className="text-xs text-blue-400 hover:underline flex items-center gap-0.5">View all <ChevronRight size={11} /></button>
            </div>
            <div className="divide-y divide-slate-700/30">
              {data.open_recommendations.map(r => (
                <button key={r.id} onClick={() => onNavigate('recommendations')} className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-slate-700/20 transition-colors">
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
