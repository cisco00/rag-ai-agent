/**
 * ConnectorSetup.tsx — Customer-Hosted Secure Database Connector
 * ==============================================================
 *
 * Web-only management UI for the customer-hosted connector feature (spec §16).
 *
 * Sections:
 *  • Connector list — status overview of all org connectors
 *  • Setup wizard  — token generation + Docker deployment instructions
 *  • Detail view   — tabs: Overview | Schema Explorer | Query Workspace |
 *                          Data Policy | Audit Log | Management
 *
 * Database credentials never appear in this UI (spec §6, §16).
 * All connector management is strictly org-admin only (enforced by backend
 * require_org_admin(); the frontend reflects this by only being rendered
 * when isOrgAdmin is true in App.tsx).
 */

import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { SqlEditor } from './SqlEditor';
import { api } from '../../lib/api';
import {
  Server,
  Plus,
  RefreshCw,
  Copy,
  CheckCircle2,
  XCircle,
  AlertCircle,
  Loader2,
  Wifi,
  WifiOff,
  Database,
  Table2,
  Key,
  Link,
  Eye,
  Code,
  ClipboardList,
  Settings2,
  Trash2,
  Power,
  PowerOff,
  ChevronRight,
  ChevronDown,
  ChevronLeft,
  ArrowLeft,
  Clock,
  Activity,
  Shield,
  Lock,
  FileText,
  Terminal,
  HelpCircle,
  RotateCcw,
  Search,
  Play,
  Square,
  Sparkles,
} from 'lucide-react';

// ── Types ──────────────────────────────────────────────────────────────────────

interface Connector {
  id: number;
  org_id: number;
  name: string;
  connector_uuid: string;
  database_type: string | null;
  status: 'pending' | 'active' | 'disconnected' | 'revoked';
  version: string | null;
  last_heartbeat: string | null;
  registered_at: string | null;
  revoked_at: string | null;
  created_at: string;
  updated_at: string;
  online: boolean;
}

interface SchemaColumn {
  name: string;
  type: string;
  nullable: boolean;
}

interface SchemaFK {
  columns: string[];
  referred_table: string;
  referred_cols: string[];
  confirmed: boolean;
}

interface SchemaTable {
  schema: string;
  name: string;
  columns: SchemaColumn[];
  primary_keys: string[];
  foreign_keys: SchemaFK[];
  indexes: { name: string; columns: string[] }[];
  row_count: number | null;
  column_count: number;
}

interface InferredRel {
  from_table: string;
  from_column: string;
  to_table: string;
  to_column: string;
  confirmed: boolean;
  note: string;
}

interface Schema {
  database_type: string;
  tables: Record<string, SchemaTable>;
  inferred_relationships: InferredRel[];
  schema_count: number;
  table_count: number;
  updated_at?: string;
}

interface DataPolicy {
  connector_id: number;
  allow_schema_transfer: boolean;
  allow_query_results: boolean;
  max_rows_per_query: number;
  max_result_bytes: number;
  allowed_schemas: string | null;
  sensitive_columns: string | null;
  allow_ai_analysis: boolean;
  metadata_only_mode: boolean;
}

interface QueryStats {
  total_queries: number;
  successful: number;
  failed: number;
  avg_duration_s: number | null;
  last_query_at: string | null;
}

interface AuditEntry {
  id: number;
  event_type: string;
  event_metadata: string | null;
  actor_id: number | null;
  created_at: string;
}

type DetailTab = 'overview' | 'schema' | 'query' | 'policy' | 'audit' | 'manage';

// ── Helpers ────────────────────────────────────────────────────────────────────

function relTime(iso: string | null): string {
  if (!iso) return '—';
  const diff = Date.now() - new Date(iso).getTime();
  if (diff < 60_000) return 'just now';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m ago`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}h ago`;
  return `${Math.floor(diff / 86_400_000)}d ago`;
}

function statusBadge(c: Connector) {
  if (c.online) return (
    <span className="flex items-center gap-1 text-xs font-medium text-emerald-400 bg-emerald-400/10 px-2 py-0.5 rounded-full">
      <Wifi className="w-3 h-3" /> Online
    </span>
  );
  if (c.status === 'revoked') return (
    <span className="flex items-center gap-1 text-xs font-medium text-red-400 bg-red-400/10 px-2 py-0.5 rounded-full">
      <XCircle className="w-3 h-3" /> Revoked
    </span>
  );
  return (
    <span className="flex items-center gap-1 text-xs font-medium text-gray-400 bg-gray-700/60 px-2 py-0.5 rounded-full">
      <WifiOff className="w-3 h-3" /> Offline
    </span>
  );
}

function CopyBtn({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };
  return (
    <button onClick={copy} className="ml-2 p-1 rounded text-gray-400 hover:text-white hover:bg-gray-700 transition-colors" title="Copy">
      {copied ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
    </button>
  );
}

function CodeBlock({ code }: { code: string }) {
  return (
    <div className="relative bg-gray-900 border border-gray-700 rounded-lg p-4 font-mono text-xs text-gray-300 overflow-x-auto">
      <CopyBtn text={code} />
      <pre className="whitespace-pre-wrap">{code}</pre>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────────────────────

export function ConnectorSetup() {
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // 'list' | 'wizard' | 'detail'
  const [view, setView] = useState<'list' | 'wizard' | 'detail'>('list');
  const [selected, setSelected] = useState<Connector | null>(null);

  const load = useCallback(async () => {
    try {
      setError(null);
      const data = await api.get<Connector[]>('/connectors/');
      setConnectors(data);
    } catch (e: any) {
      setError(e.message || 'Failed to load connectors.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // Auto-refresh every 15 s while list view is active
  useEffect(() => {
    if (view !== 'list') return;
    const t = setInterval(load, 15_000);
    return () => clearInterval(t);
  }, [view, load]);

  const openDetail = async (c: Connector) => {
    try {
      const full = await api.get<Connector & { schema: Schema | null }>(`/connectors/${c.id}`);
      setSelected({ ...full });
    } catch {
      setSelected(c);
    }
    setView('detail');
  };

  if (loading) return (
    <div className="flex items-center justify-center h-64">
      <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
    </div>
  );

  return (
    <div className="p-6 space-y-6 max-w-5xl mx-auto">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          {(view === 'wizard' || view === 'detail') && (
            <button
              onClick={() => { setView('list'); setSelected(null); load(); }}
              className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-gray-700 transition-colors"
            >
              <ArrowLeft className="w-5 h-5" />
            </button>
          )}
          <div className="p-2 rounded-lg bg-blue-500/10">
            <Server className="w-5 h-5 text-blue-400" />
          </div>
          <div>
            <h2 className="text-lg font-semibold text-white">
              {view === 'wizard' ? 'Connect a Customer-Hosted Database' :
               view === 'detail' ? (selected?.name ?? 'Connector') :
               'Customer-Hosted Connectors'}
            </h2>
            <p className="text-xs text-gray-400">
              {view === 'list'
                ? 'Database credentials remain in your environment — they never leave your infrastructure.'
                : view === 'wizard'
                ? 'Follow the steps below to deploy and register your connector.'
                : `${selected?.database_type ?? 'Database'} · ${selected?.connector_uuid?.slice(0, 8)}…`}
            </p>
          </div>
        </div>
        {view === 'list' && (
          <div className="flex items-center gap-2">
            <button onClick={load} className="p-2 rounded-lg text-gray-400 hover:text-white hover:bg-gray-700 transition-colors" title="Refresh">
              <RefreshCw className="w-4 h-4" />
            </button>
            <button
              onClick={() => setView('wizard')}
              className="flex items-center gap-2 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors"
            >
              <Plus className="w-4 h-4" /> New Connector
            </button>
          </div>
        )}
      </div>

      {error && (
        <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0" />{error}
        </div>
      )}

      {/* Views */}
      {view === 'list' && (
        <ConnectorList connectors={connectors} onSelect={openDetail} />
      )}
      {view === 'wizard' && (
        <SetupWizard onDone={() => { load(); setView('list'); }} />
      )}
      {view === 'detail' && selected && (
        <ConnectorDetail
          connector={selected}
          onRefresh={() => openDetail(selected)}
          onBack={() => { setView('list'); setSelected(null); load(); }}
        />
      )}
    </div>
  );
}

// ── Connector List ─────────────────────────────────────────────────────────────

function ConnectorList({ connectors, onSelect }: {
  connectors: Connector[];
  onSelect: (c: Connector) => void;
}) {
  if (connectors.length === 0) return (
    <div className="border border-dashed border-gray-700 rounded-xl p-12 text-center">
      <Server className="w-10 h-10 text-gray-600 mx-auto mb-3" />
      <p className="text-gray-400 font-medium">No connectors configured</p>
      <p className="text-gray-500 text-sm mt-1">Click "New Connector" to get started.</p>
    </div>
  );

  return (
    <div className="space-y-3">
      {connectors.map(c => (
        <button
          key={c.id}
          onClick={() => onSelect(c)}
          className="w-full text-left bg-gray-800/40 border border-gray-700/60 hover:border-blue-500/40 rounded-xl p-4 transition-all group"
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className={`p-2 rounded-lg ${c.online ? 'bg-emerald-500/10' : 'bg-gray-700/40'}`}>
                <Database className={`w-4 h-4 ${c.online ? 'text-emerald-400' : 'text-gray-500'}`} />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-medium text-white text-sm">{c.name}</span>
                  {statusBadge(c)}
                </div>
                <p className="text-xs text-gray-500 mt-0.5">
                  {c.database_type ?? 'Unknown DB'} · Last heartbeat: {relTime(c.last_heartbeat)}
                  {c.version && ` · v${c.version}`}
                </p>
              </div>
            </div>
            <ChevronRight className="w-4 h-4 text-gray-600 group-hover:text-gray-400 transition-colors" />
          </div>
        </button>
      ))}
    </div>
  );
}

// ── Setup Wizard ───────────────────────────────────────────────────────────────

type WizardStep = 'intro' | 'token' | 'deploy' | 'waiting' | 'done';

function SetupWizard({ onDone }: { onDone: () => void }) {
  const [step, setStep] = useState<WizardStep>('intro');
  const [token, setToken] = useState<string | null>(null);
  const [tokenExpiry, setTokenExpiry] = useState<number>(60);
  const [connectorName, setConnectorName] = useState('production-connector');
  const [dbType, setDbType] = useState('postgresql');
  const [issuing, setIssuing] = useState(false);
  const [issueError, setIssueError] = useState<string | null>(null);

  const apiUrl = window.__VANTAGE_API_URL__ || (import.meta as any).env?.VITE_API_URL || 'https://api.your-vantage-domain.com';

  const issueToken = async () => {
    setIssuing(true);
    setIssueError(null);
    try {
      const res = await api.post<{ registration_token: string; expires_in_minutes: number }>('/connectors/registration-token');
      setToken(res.registration_token);
      setTokenExpiry(res.expires_in_minutes);
      setStep('deploy');
    } catch (e: any) {
      setIssueError(e.message || 'Failed to issue token.');
    } finally {
      setIssuing(false);
    }
  };

  const envFile = `# .env — Vantage AI Connector configuration
# NEVER commit this file to source control.

VANTAGE_API_URL=${apiUrl}
VANTAGE_REGISTRATION_TOKEN=${token ?? '<your-token>'}
CONNECTOR_NAME=${connectorName}

# Database (choose Option A or B)
# Option A — full connection string
# DB_CONNECTION_STRING=postgresql://readonly_user:password@your-db-host:5432/mydb

# Option B — individual fields
DB_TYPE=${dbType}
DB_HOST=your-db-host
DB_PORT=5432
DB_NAME=mydb
DB_USER=readonly_user
DB_PASSWORD=changeme

MAX_RESULT_ROWS=5000
QUERY_TIMEOUT=60
LOG_LEVEL=INFO`;

  const dockerRun = `docker run -d \\
  --name vantage-connector \\
  --restart unless-stopped \\
  --env-file .env \\
  -v vantage-data:/data \\
  -p 127.0.0.1:8080:8080 \\
  --security-opt no-new-privileges:true \\
  vantageai/connector:latest`;

  const dockerCompose = `# docker-compose.yml
version: "3.9"
services:
  connector:
    image: vantageai/connector:latest
    container_name: vantage-connector
    restart: unless-stopped
    env_file: .env
    volumes:
      - connector-data:/data
    ports:
      - "127.0.0.1:8080:8080"
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp

volumes:
  connector-data:`;

  const steps = [
    { key: 'intro',   label: 'Overview' },
    { key: 'token',   label: 'Configure' },
    { key: 'deploy',  label: 'Deploy' },
    { key: 'waiting', label: 'Verify' },
  ] as const;

  const stepIdx = steps.findIndex(s => s.key === step);

  return (
    <div className="space-y-6">
      {/* Step indicator */}
      {step !== 'done' && (
        <div className="flex items-center gap-2">
          {steps.map((s, i) => (
            <div key={s.key} className="flex items-center gap-2">
              <div className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-bold
                ${i < stepIdx ? 'bg-emerald-500 text-white' :
                  i === stepIdx ? 'bg-blue-500 text-white' :
                  'bg-gray-700 text-gray-400'}`}>
                {i < stepIdx ? <CheckCircle2 className="w-3.5 h-3.5" /> : i + 1}
              </div>
              <span className={`text-sm ${i === stepIdx ? 'text-white font-medium' : 'text-gray-500'}`}>{s.label}</span>
              {i < steps.length - 1 && <ChevronRight className="w-3.5 h-3.5 text-gray-600" />}
            </div>
          ))}
        </div>
      )}

      {/* Step: Intro */}
      {step === 'intro' && (
        <div className="space-y-5">
          <div className="bg-blue-500/5 border border-blue-500/20 rounded-xl p-5">
            <div className="flex items-start gap-3">
              <Shield className="w-5 h-5 text-blue-400 mt-0.5 shrink-0" />
              <div>
                <p className="text-sm font-semibold text-white mb-1">Customer-Hosted — Database credentials remain in your environment.</p>
                <p className="text-sm text-gray-400">
                  The connector runs inside your own cloud, VPC, or on-premises infrastructure.
                  It initiates an encrypted outbound WebSocket to Vantage AI — your database
                  is never exposed to the public internet, and no credentials are ever sent to us.
                </p>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {[
              { icon: Lock, title: 'Credentials stay local', desc: 'DB passwords live only inside the connector process in your environment.' },
              { icon: Activity, title: 'Outbound-only', desc: 'The connector initiates the connection. No inbound ports needed on your database.' },
              { icon: Terminal, title: 'Docker deployment', desc: 'Deploy in minutes with Docker. Compatible with AWS, Azure, GCP, and on-premises.' },
            ].map(({ icon: Icon, title, desc }) => (
              <div key={title} className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4">
                <Icon className="w-5 h-5 text-blue-400 mb-2" />
                <p className="text-sm font-medium text-white">{title}</p>
                <p className="text-xs text-gray-500 mt-1">{desc}</p>
              </div>
            ))}
          </div>

          <div className="text-sm text-gray-400 space-y-2">
            <p className="font-medium text-gray-300">How it works:</p>
            <ol className="list-decimal list-inside space-y-1 text-gray-500">
              <li>Generate a one-time registration token below.</li>
              <li>Deploy the Vantage connector Docker image in your environment.</li>
              <li>Set the token and your database credentials in the connector's .env file.</li>
              <li>The connector registers itself, establishes the encrypted connection, and discovers your schema.</li>
            </ol>
          </div>

          <button
            onClick={() => setStep('token')}
            className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors"
          >
            Get started →
          </button>
        </div>
      )}

      {/* Step: Configure */}
      {step === 'token' && (
        <div className="space-y-5">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-gray-400">Connector name</label>
              <input
                value={connectorName}
                onChange={e => setConnectorName(e.target.value)}
                placeholder="e.g. production-postgres"
                className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white placeholder-gray-600 focus:outline-none focus:border-blue-500"
              />
              <p className="text-xs text-gray-600">A human-readable label for this connector.</p>
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-gray-400">Database type</label>
              <select
                value={dbType}
                onChange={e => setDbType(e.target.value)}
                className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
              >
                <option value="postgresql">PostgreSQL</option>
                <option value="mysql">MySQL</option>
                <option value="sqlite">SQLite</option>
                <option value="mssql">SQL Server</option>
              </select>
            </div>
          </div>

          {issueError && (
            <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
              <AlertCircle className="w-4 h-4 shrink-0" />{issueError}
            </div>
          )}

          <button
            onClick={issueToken}
            disabled={issuing || !connectorName.trim()}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white text-sm rounded-lg transition-colors"
          >
            {issuing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Key className="w-4 h-4" />}
            Generate registration token
          </button>
        </div>
      )}

      {/* Step: Deploy */}
      {step === 'deploy' && token && (
        <div className="space-y-5">
          <div className="bg-amber-500/10 border border-amber-500/20 rounded-xl p-4 flex items-start gap-3">
            <AlertCircle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
            <div className="text-sm text-amber-300">
              <span className="font-semibold">Token expires in {tokenExpiry} minutes.</span>
              {' '}This token is single-use. Once the connector registers, the token is consumed.
              Do not share it; treat it like a password.
            </div>
          </div>

          <div className="space-y-4">
            <Section title="1. Create your .env file" icon={FileText}>
              <p className="text-xs text-gray-500 mb-2">Fill in your database credentials. This file stays in your environment — never sent to Vantage AI.</p>
              <CodeBlock code={envFile} />
            </Section>

            <Section title="2a. Deploy with Docker Compose (recommended)" icon={Terminal}>
              <CodeBlock code={dockerCompose} />
              <div className="mt-2 font-mono text-xs text-gray-300 bg-gray-900 border border-gray-700 rounded-lg p-3">
                docker compose up -d<CopyBtn text="docker compose up -d" />
              </div>
            </Section>

            <Section title="2b. Deploy with docker run (alternative)" icon={Terminal}>
              <CodeBlock code={dockerRun} />
            </Section>

            <Section title="3. Check connector logs" icon={Activity}>
              <div className="font-mono text-xs text-gray-300 bg-gray-900 border border-gray-700 rounded-lg p-3">
                docker compose logs -f connector<CopyBtn text="docker compose logs -f connector" />
              </div>
              <p className="text-xs text-gray-500 mt-2">
                You should see <code className="text-blue-300">Registered.</code> and <code className="text-blue-300">Authenticated. Connector is live.</code>
              </p>
            </Section>
          </div>

          <div className="flex items-center gap-3 pt-2">
            <button
              onClick={() => setStep('waiting')}
              className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors"
            >
              I've deployed the connector →
            </button>
            <button
              onClick={() => { setToken(null); setStep('token'); }}
              className="px-4 py-2 text-gray-400 hover:text-white text-sm transition-colors"
            >
              Generate a new token
            </button>
          </div>
        </div>
      )}

      {/* Step: Waiting */}
      {step === 'waiting' && (
        <WaitingForConnector name={connectorName} onConnected={onDone} />
      )}

      {/* Done */}
      {step === 'done' && (
        <div className="text-center py-10">
          <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto mb-3" />
          <p className="text-white font-semibold text-lg">Connector connected!</p>
          <p className="text-gray-400 text-sm mt-1">Schema discovery is in progress.</p>
          <button onClick={onDone} className="mt-4 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors">
            View connector →
          </button>
        </div>
      )}
    </div>
  );
}

function Section({ title, icon: Icon, children }: { title: string; icon: any; children: React.ReactNode }) {
  return (
    <div className="bg-gray-800/30 border border-gray-700/60 rounded-xl p-4 space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium text-gray-300">
        <Icon className="w-4 h-4 text-blue-400" /> {title}
      </div>
      {children}
    </div>
  );
}

function WaitingForConnector({ name, onConnected }: { name: string; onConnected: () => void }) {
  const [checking, setChecking] = useState(false);
  const [found, setFound] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const check = async () => {
    setChecking(true);
    setError(null);
    try {
      const list = await api.get<Connector[]>('/connectors/');
      const match = list.find(c => c.name === name && c.online);
      if (match) {
        setFound(true);
        setTimeout(onConnected, 1500);
      } else {
        setError('Connector not yet online. Check Docker logs and try again.');
      }
    } catch (e: any) {
      setError(e.message);
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="space-y-5 text-center py-6">
      {found ? (
        <>
          <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto" />
          <p className="text-white font-semibold">Connector is online!</p>
        </>
      ) : (
        <>
          <Server className="w-10 h-10 text-gray-500 mx-auto" />
          <div>
            <p className="text-white font-medium">Waiting for connector to connect…</p>
            <p className="text-gray-500 text-sm mt-1">
              Start the connector with <code className="text-blue-300 text-xs">docker compose up -d</code> and check the logs.
            </p>
          </div>
          {error && (
            <div className="text-left mx-auto max-w-md flex items-center gap-2 p-3 bg-amber-500/10 border border-amber-500/20 rounded-lg text-amber-300 text-sm">
              <AlertCircle className="w-4 h-4 shrink-0" />{error}
            </div>
          )}
          <button
            onClick={check}
            disabled={checking}
            className="flex items-center gap-2 mx-auto px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm rounded-lg transition-colors"
          >
            {checking ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
            Check connection status
          </button>
        </>
      )}
    </div>
  );
}

// ── Connector Detail ───────────────────────────────────────────────────────────

function ConnectorDetail({ connector, onRefresh, onBack }: {
  connector: Connector;
  onRefresh: () => void;
  onBack: () => void;
}) {
  const [tab, setTab] = useState<DetailTab>('overview');

  const tabs: { id: DetailTab; label: string; icon: any }[] = [
    { id: 'overview', label: 'Overview',  icon: Activity },
    { id: 'schema',   label: 'Schema',    icon: Database },
    { id: 'query',    label: 'Query',     icon: Code },
    { id: 'policy',   label: 'Policy',    icon: Shield },
    { id: 'audit',    label: 'Audit',     icon: ClipboardList },
    { id: 'manage',   label: 'Manage',    icon: Settings2 },
  ];

  return (
    <div className="space-y-5">
      {/* Tab bar */}
      <div className="flex gap-1 bg-gray-800/50 rounded-lg p-1 w-fit flex-wrap">
        {tabs.map(t => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-medium transition-colors
              ${tab === t.id ? 'bg-gray-700 text-white' : 'text-gray-400 hover:text-gray-200'}`}
          >
            <t.icon className="w-3.5 h-3.5" />{t.label}
          </button>
        ))}
      </div>

      {tab === 'overview' && <OverviewTab connector={connector} onRefresh={onRefresh} />}
      {tab === 'schema'   && <SchemaTab connector={connector} />}
      {tab === 'query'    && <QueryTab connector={connector} />}
      {tab === 'policy'   && <PolicyTab connector={connector} />}
      {tab === 'audit'    && <AuditTab connector={connector} />}
      {tab === 'manage'   && <ManageTab connector={connector} onRevoked={onBack} />}
    </div>
  );
}

// ── Overview Tab ───────────────────────────────────────────────────────────────

function OverviewTab({ connector, onRefresh }: { connector: Connector; onRefresh: () => void }) {
  const [stats, setStats] = useState<QueryStats | null>(null);

  useEffect(() => {
    api.get<QueryStats>(`/connectors/${connector.id}/stats`)
      .then(setStats)
      .catch(() => {});
  }, [connector.id]);

  return (
    <div className="space-y-5">
      {/* Status card */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[
          { label: 'Status',          value: statusBadge(connector) },
          { label: 'Last heartbeat',  value: <span className="text-sm text-gray-300">{relTime(connector.last_heartbeat)}</span> },
          { label: 'Database',        value: <span className="text-sm text-gray-300">{connector.database_type ?? '—'}</span> },
          { label: 'Version',         value: <span className="text-sm text-gray-300">{connector.version ?? '—'}</span> },
        ].map(item => (
          <div key={item.label} className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4">
            <p className="text-xs text-gray-500 mb-1">{item.label}</p>
            {item.value}
          </div>
        ))}
      </div>

      {/* Query stats */}
      {stats && (
        <div className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4">
          <p className="text-xs font-medium text-gray-400 mb-3">Query statistics</p>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            {[
              { label: 'Total queries',  value: stats.total_queries ?? 0 },
              { label: 'Successful',     value: stats.successful ?? 0 },
              { label: 'Failed',         value: stats.failed ?? 0 },
              { label: 'Avg duration',   value: stats.avg_duration_s != null ? `${stats.avg_duration_s.toFixed(2)}s` : '—' },
            ].map(s => (
              <div key={s.label}>
                <p className="text-xl font-semibold text-white">{s.value}</p>
                <p className="text-xs text-gray-500">{s.label}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Meta */}
      <div className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4 text-xs text-gray-500 space-y-1">
        <p>UUID: <span className="font-mono text-gray-400">{connector.connector_uuid}</span></p>
        <p>Registered: {connector.registered_at ? new Date(connector.registered_at).toLocaleString() : '—'}</p>
        <p>Created: {new Date(connector.created_at).toLocaleString()}</p>
      </div>

      <button onClick={onRefresh} className="flex items-center gap-2 text-sm text-gray-400 hover:text-white transition-colors">
        <RefreshCw className="w-4 h-4" /> Refresh
      </button>
    </div>
  );
}

// ── Schema Tab ─────────────────────────────────────────────────────────────────

function SchemaTab({ connector }: { connector: Connector }) {
  const [schema, setSchema] = useState<Schema | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await api.get<{ schema: Schema | null }>(`/connectors/${connector.id}`);
      setSchema(data.schema ?? null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [connector.id]);

  useEffect(() => { load(); }, [load]);

  const refresh = async () => {
    setRefreshing(true);
    try {
      await api.post(`/connectors/${connector.id}/schema/refresh`);
      setTimeout(load, 2000);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRefreshing(false);
    }
  };

  if (loading) return <Loader2 className="w-5 h-5 animate-spin text-blue-400 mx-auto mt-8" />;

  if (!schema) return (
    <div className="text-center py-10 space-y-3">
      <Database className="w-10 h-10 text-gray-600 mx-auto" />
      <p className="text-gray-400">Schema not yet discovered.</p>
      {connector.online && (
        <button onClick={refresh} disabled={refreshing} className="flex items-center gap-2 mx-auto px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-sm rounded-lg transition-colors">
          {refreshing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
          Request schema discovery
        </button>
      )}
    </div>
  );

  const tableKeys = Object.keys(schema.tables).filter(k =>
    !search || k.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div className="space-y-4">
      {/* Header row */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="text-sm text-gray-400">
          <span className="text-white font-medium">{schema.table_count}</span> tables ·
          <span className="text-white font-medium ml-1">{schema.schema_count}</span> schemas ·
          <span className="text-gray-500 ml-1">Last sync: {relTime(schema.updated_at ?? null)}</span>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-gray-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Filter tables…"
              className="pl-8 pr-3 py-1.5 bg-gray-900 border border-gray-700 rounded-lg text-sm text-white placeholder-gray-600 focus:outline-none focus:border-blue-500 w-48"
            />
          </div>
          <button onClick={refresh} disabled={refreshing || !connector.online} className="flex items-center gap-1.5 px-2.5 py-1.5 text-xs text-gray-400 hover:text-white border border-gray-700 rounded-lg transition-colors disabled:opacity-40">
            {refreshing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0" />{error}
        </div>
      )}

      {/* Table list */}
      <div className="space-y-2">
        {tableKeys.map(key => {
          const tbl = schema.tables[key];
          const open = expanded[key];
          return (
            <div key={key} className="bg-gray-800/40 border border-gray-700/60 rounded-xl overflow-hidden">
              <button
                onClick={() => setExpanded(prev => ({ ...prev, [key]: !open }))}
                className="w-full flex items-center justify-between p-3 text-left hover:bg-gray-700/30 transition-colors"
              >
                <div className="flex items-center gap-2">
                  <Table2 className="w-4 h-4 text-blue-400" />
                  <span className="text-sm font-medium text-white">{key}</span>
                  <span className="text-xs text-gray-500">{tbl.column_count} cols</span>
                  {tbl.row_count != null && <span className="text-xs text-gray-500">· {tbl.row_count.toLocaleString()} rows</span>}
                </div>
                {open ? <ChevronDown className="w-4 h-4 text-gray-500" /> : <ChevronRight className="w-4 h-4 text-gray-500" />}
              </button>
              {open && (
                <div className="border-t border-gray-700/60 p-3">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-gray-500">
                        <th className="text-left pb-1 font-medium">Column</th>
                        <th className="text-left pb-1 font-medium">Type</th>
                        <th className="text-left pb-1 font-medium">Nullable</th>
                        <th className="text-left pb-1 font-medium">Keys</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-800">
                      {tbl.columns.map(col => (
                        <tr key={col.name} className="hover:bg-gray-700/20">
                          <td className="py-1 font-mono text-gray-300">{col.name}</td>
                          <td className="py-1 text-gray-500">{col.type}</td>
                          <td className="py-1 text-gray-500">{col.nullable ? 'yes' : 'no'}</td>
                          <td className="py-1 flex items-center gap-1 flex-wrap">
                            {tbl.primary_keys.includes(col.name) && (
                              <span className="bg-yellow-500/20 text-yellow-400 px-1 py-0.5 rounded text-[10px]">PK</span>
                            )}
                            {tbl.foreign_keys.filter(fk => fk.columns.includes(col.name)).map((fk, i) => (
                              <span key={i} className="bg-blue-500/20 text-blue-400 px-1 py-0.5 rounded text-[10px]" title={`→ ${fk.referred_table}(${fk.referred_cols.join(',')})`}>FK</span>
                            ))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {tbl.foreign_keys.length > 0 && (
                    <div className="mt-3 pt-2 border-t border-gray-800">
                      <p className="text-[10px] text-gray-500 font-medium mb-1">Relationships</p>
                      {tbl.foreign_keys.map((fk, i) => (
                        <p key={i} className="text-[10px] text-gray-500">
                          <span className="text-gray-400">{fk.columns.join(', ')}</span>
                          {' → '}
                          <span className="text-gray-400">{fk.referred_table}({fk.referred_cols.join(', ')})</span>
                          {' '}
                          <span className="text-emerald-500/80">{fk.confirmed ? '✓ confirmed' : '~ inferred'}</span>
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Inferred relationships */}
      {schema.inferred_relationships.length > 0 && (
        <div className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4">
          <p className="text-xs font-medium text-gray-400 mb-2">Inferred relationships (column naming conventions)</p>
          <div className="space-y-1">
            {schema.inferred_relationships.map((r, i) => (
              <p key={i} className="text-xs text-gray-500">
                <span className="text-gray-400">{r.from_table}.{r.from_column}</span>
                {' → '}
                <span className="text-gray-400">{r.to_table}.{r.to_column}</span>
                {' '}
                <span className="text-gray-600 italic">{r.note}</span>
              </p>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

// ── Query Workspace Tab ────────────────────────────────────────────────────────

type QueryMode = 'sql' | 'nl';

interface QueryResult {
  columns: string[];
  rows: any[][];
  row_count: number;
  generated_sql?: string;   // only present in NL mode
  question?: string;
}

function QueryTab({ connector }: { connector: Connector }) {
  const [mode, setMode]         = useState<QueryMode>('sql');
  const [sql, setSql]           = useState('SELECT * FROM <table_name> LIMIT 100;');
  const [question, setQuestion] = useState('');
  const [maxRows, setMaxRows]   = useState(1000);
  const [running, setRunning]   = useState(false);
  const [result, setResult]     = useState<QueryResult | null>(null);
  const [error, setError]       = useState<string | null>(null);

  // Build schema hint for SQL autocomplete from cached schema tab data
  const sqlSchema = useMemo(() => {
    const schemaData = (connector as any).cached_schema;
    if (!schemaData?.tables) return undefined;
    const tables = Object.keys(schemaData.tables);
    const columns: Record<string, string[]> = {};
    for (const [tname, tdef] of Object.entries(schemaData.tables as Record<string, any>)) {
      columns[tname] = (tdef.columns ?? []).map((c: any) => c.name);
    }
    return { tables, columns };
  }, [connector]);

  const runSQL = async () => {
    if (!connector.online) return;
    setRunning(true); setError(null); setResult(null);
    try {
      const data = await api.post<QueryResult>(
        `/connectors/${connector.id}/query`,
        { sql, max_rows: maxRows }
      );
      setResult(data);
    } catch (e: any) { setError(e.message); }
    finally { setRunning(false); }
  };

  const runNL = async () => {
    if (!connector.online || !question.trim()) return;
    setRunning(true); setError(null); setResult(null);
    try {
      const data = await api.post<QueryResult>(
        `/connectors/${connector.id}/nl-query`,
        { question: question.trim(), max_rows: maxRows }
      );
      setResult(data);
    } catch (e: any) { setError(e.message); }
    finally { setRunning(false); }
  };

  const switchMode = (m: QueryMode) => {
    setMode(m);
    setResult(null);
    setError(null);
  };

  return (
    <div className="space-y-4">
      {!connector.online && (
        <div className="flex items-center gap-2 p-3 bg-amber-500/10 border border-amber-500/20 rounded-lg text-amber-300 text-sm">
          <WifiOff className="w-4 h-4 shrink-0" /> Connector is offline — queries are unavailable.
        </div>
      )}

      {/* Mode toggle */}
      <div className="flex items-center gap-1 p-1 bg-gray-800/60 border border-gray-700/60 rounded-lg w-fit">
        <button
          onClick={() => switchMode('sql')}
          className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
            mode === 'sql'
              ? 'bg-blue-600 text-white'
              : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          <Code className="w-3.5 h-3.5" /> SQL
        </button>
        <button
          onClick={() => switchMode('nl')}
          className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
            mode === 'nl'
              ? 'bg-purple-600 text-white'
              : 'text-gray-400 hover:text-gray-200'
          }`}
        >
          <Sparkles className="w-3.5 h-3.5" /> Ask in English
        </button>
      </div>

      {/* ── SQL mode ── */}
      {mode === 'sql' && (
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <label className="text-xs font-medium text-gray-400 flex items-center gap-1.5">
              <Shield className="w-3.5 h-3.5 text-emerald-400" />
              Read-only SQL — SELECT statements only
            </label>
            <MaxRowsPicker value={maxRows} onChange={setMaxRows} />
          </div>
          <SqlEditor
            value={sql}
            onChange={setSql}
            onRun={runSQL}
            schema={sqlSchema}
            height="160px"
            placeholder="SELECT * FROM table_name LIMIT 100;"
          />
          <button
            onClick={runSQL}
            disabled={running || !connector.online || !sql.trim()}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white text-sm rounded-lg transition-colors"
          >
            {running ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
            {running ? 'Running…' : 'Run query'}
          </button>
        </div>
      )}

      {/* ── NL-to-SQL mode ── */}
      {mode === 'nl' && (
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <label className="text-xs font-medium text-gray-400 flex items-center gap-1.5">
              <Sparkles className="w-3.5 h-3.5 text-purple-400" />
              Describe what you want — the AI writes the SQL
            </label>
            <MaxRowsPicker value={maxRows} onChange={setMaxRows} />
          </div>
          <textarea
            value={question}
            onChange={e => setQuestion(e.target.value)}
            rows={3}
            placeholder="e.g. Show me last month's top 10 customers by revenue"
            className="w-full bg-gray-900 border border-gray-700 rounded-xl p-3 text-sm text-gray-300 placeholder-gray-600 focus:outline-none focus:border-purple-500 resize-none font-sans"
            onKeyDown={e => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) runNL();
            }}
          />
          <button
            onClick={runNL}
            disabled={running || !connector.online || !question.trim()}
            className="flex items-center gap-2 px-4 py-2 bg-purple-600 hover:bg-purple-500 disabled:opacity-50 disabled:cursor-not-allowed text-white text-sm rounded-lg transition-colors"
          >
            {running ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
            {running ? 'Generating & running…' : 'Ask'}
          </button>
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="flex items-start gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />{error}
        </div>
      )}

      {/* Generated SQL disclosure (NL mode) */}
      {result?.generated_sql && (
        <details className="group">
          <summary className="flex items-center gap-2 cursor-pointer text-xs text-purple-400 hover:text-purple-300 select-none list-none">
            <Code className="w-3.5 h-3.5" />
            <span>View generated SQL</span>
            <ChevronDown className="w-3 h-3 ml-auto transition-transform group-open:rotate-180" />
          </summary>
          <div className="mt-2 relative">
            <pre className="bg-gray-900 border border-gray-700 rounded-xl p-3 text-xs font-mono text-gray-300 overflow-auto max-h-40 whitespace-pre-wrap">
              {result.generated_sql}
            </pre>
            <CopyBtn text={result.generated_sql} />
          </div>
        </details>
      )}

      {/* Results */}
      {result && (
        <div className="space-y-2">
          <p className="text-xs text-gray-500">
            {result.row_count} row{result.row_count !== 1 ? 's' : ''} returned
          </p>
          <div className="overflow-auto max-h-96 border border-gray-700 rounded-xl">
            <table className="w-full text-xs text-left">
              <thead className="sticky top-0 bg-gray-800 text-gray-400 border-b border-gray-700">
                <tr>
                  {result.columns.map(col => (
                    <th key={col} className="px-3 py-2 font-medium whitespace-nowrap">{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-800">
                {result.rows.map((row, i) => (
                  <tr key={i} className="hover:bg-gray-700/20">
                    {row.map((cell, j) => (
                      <td key={j} className="px-3 py-1.5 text-gray-300 font-mono whitespace-nowrap">
                        {cell === null ? <span className="text-gray-600 italic">null</span> : String(cell)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

// Small shared helper used by QueryTab
function MaxRowsPicker({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-xs text-gray-500">Max rows:</span>
      <select
        value={value}
        onChange={e => onChange(Number(e.target.value))}
        className="bg-gray-900 border border-gray-700 rounded px-2 py-0.5 text-xs text-white"
      >
        {[100, 500, 1000, 5000].map(n => <option key={n} value={n}>{n}</option>)}
      </select>
    </div>
  );
}

// ── Policy Tab ─────────────────────────────────────────────────────────────────

function PolicyTab({ connector }: { connector: Connector }) {
  const [policy, setPolicy] = useState<Partial<DataPolicy> | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<DataPolicy>(`/connectors/${connector.id}/policy`)
      .then(setPolicy)
      .catch(e => setError(e.message));
  }, [connector.id]);

  const save = async () => {
    if (!policy) return;
    setSaving(true);
    setError(null);
    try {
      await api.put(`/connectors/${connector.id}/policy`, policy);
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  };

  if (!policy) return <Loader2 className="w-5 h-5 animate-spin text-blue-400 mx-auto mt-8" />;

  const toggle = (key: keyof DataPolicy) =>
    setPolicy(p => p ? { ...p, [key]: !p[key] } : p);

  return (
    <div className="space-y-5">
      <p className="text-sm text-gray-400">
        Control what information leaves your environment. The connector enforces these independently.
      </p>

      <div className="space-y-3">
        {([
          { key: 'allow_schema_transfer', label: 'Allow schema metadata transfer', desc: 'Permit table/column info to be sent to Vantage AI.' },
          { key: 'allow_query_results',   label: 'Allow query result transfer',    desc: 'Permit query results to be returned to Vantage AI.' },
          { key: 'allow_ai_analysis',     label: 'Allow AI analysis of results',   desc: 'Allow query results to be used for AI insights and charts.' },
          { key: 'metadata_only_mode',    label: 'Metadata-only mode',             desc: 'Inspect schema structure only — no table contents transferred.' },
        ] as const).map(({ key, label, desc }) => (
          <div key={key} className="flex items-center justify-between bg-gray-800/40 border border-gray-700/60 rounded-xl p-4">
            <div>
              <p className="text-sm font-medium text-white">{label}</p>
              <p className="text-xs text-gray-500 mt-0.5">{desc}</p>
            </div>
            <button
              onClick={() => toggle(key as keyof DataPolicy)}
              className={`w-10 h-5 rounded-full transition-colors relative ${policy[key as keyof DataPolicy] ? 'bg-blue-600' : 'bg-gray-700'}`}
            >
              <span className={`absolute top-0.5 w-4 h-4 bg-white rounded-full transition-transform ${policy[key as keyof DataPolicy] ? 'left-5' : 'left-0.5'}`} />
            </button>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-1.5">
          <label className="text-xs font-medium text-gray-400">Max rows per query</label>
          <input
            type="number"
            min={1}
            max={50000}
            value={policy.max_rows_per_query ?? 5000}
            onChange={e => setPolicy(p => p ? { ...p, max_rows_per_query: Number(e.target.value) } : p)}
            className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
          />
        </div>
        <div className="space-y-1.5">
          <label className="text-xs font-medium text-gray-400">Max result size (bytes)</label>
          <input
            type="number"
            min={1024}
            value={policy.max_result_bytes ?? 10_485_760}
            onChange={e => setPolicy(p => p ? { ...p, max_result_bytes: Number(e.target.value) } : p)}
            className="w-full bg-gray-900 border border-gray-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
          />
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0" />{error}
        </div>
      )}

      <button
        onClick={save}
        disabled={saving}
        className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm rounded-lg transition-colors"
      >
        {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : saved ? <CheckCircle2 className="w-4 h-4 text-emerald-400" /> : null}
        {saved ? 'Saved!' : 'Save policy'}
      </button>
    </div>
  );
}

// ── Audit Tab ──────────────────────────────────────────────────────────────────

function AuditTab({ connector }: { connector: Connector }) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<AuditEntry[]>(`/connectors/${connector.id}/audit?limit=100`)
      .then(setEntries)
      .catch(e => setError(e.message))
      .finally(() => setLoading(false));
  }, [connector.id]);

  const eventColor = (ev: string) => {
    if (ev.includes('REVOK')) return 'text-red-400 bg-red-400/10';
    if (ev.includes('ERROR') || ev.includes('FAIL')) return 'text-amber-400 bg-amber-400/10';
    if (ev.includes('CONNECT')) return 'text-emerald-400 bg-emerald-400/10';
    return 'text-gray-400 bg-gray-700/40';
  };

  if (loading) return <Loader2 className="w-5 h-5 animate-spin text-blue-400 mx-auto mt-8" />;

  return (
    <div className="space-y-3">
      {error && (
        <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0" />{error}
        </div>
      )}
      {entries.length === 0 ? (
        <div className="text-center py-10 text-gray-500 text-sm">No audit events yet.</div>
      ) : (
        <div className="space-y-1.5">
          {entries.map(e => (
            <div key={e.id} className="flex items-start gap-3 bg-gray-800/40 border border-gray-700/40 rounded-xl p-3">
              <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded whitespace-nowrap mt-0.5 ${eventColor(e.event_type)}`}>
                {e.event_type}
              </span>
              <div className="flex-1 min-w-0">
                {e.event_metadata && e.event_metadata !== '{}' && (
                  <p className="text-xs text-gray-500 font-mono truncate">{e.event_metadata}</p>
                )}
                <p className="text-xs text-gray-600 mt-0.5">{new Date(e.created_at).toLocaleString()}</p>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Manage Tab ─────────────────────────────────────────────────────────────────

function ManageTab({ connector, onRevoked }: { connector: Connector; onRevoked: () => void }) {
  const [rotating, setRotating] = useState(false);
  const [newCred, setNewCred] = useState<string | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const rotateCred = async () => {
    setRotating(true);
    setError(null);
    try {
      const res = await api.post<{ new_credential: string; notice: string }>(
        `/connectors/${connector.id}/credential/rotate`
      );
      setNewCred(res.new_credential);
      setSuccess(res.notice);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setRotating(false);
    }
  };

  const disconnect = async () => {
    setDisconnecting(true);
    setError(null);
    try {
      await api.post(`/connectors/${connector.id}/disconnect`);
      setSuccess('Connector disconnected. It will reconnect automatically.');
    } catch (e: any) {
      setError(e.message);
    } finally {
      setDisconnecting(false);
    }
  };

  const revoke = async () => {
    setRevoking(true);
    setError(null);
    try {
      await api.delete(`/connectors/${connector.id}`);
      setTimeout(onRevoked, 1200);
    } catch (e: any) {
      setError(e.message);
      setRevoking(false);
    }
  };

  return (
    <div className="space-y-5">
      {error && (
        <div className="flex items-center gap-2 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          <AlertCircle className="w-4 h-4 shrink-0" />{error}
        </div>
      )}
      {success && !newCred && (
        <div className="flex items-center gap-2 p-3 bg-emerald-500/10 border border-emerald-500/20 rounded-lg text-emerald-400 text-sm">
          <CheckCircle2 className="w-4 h-4 shrink-0" />{success}
        </div>
      )}

      {/* Credential rotation */}
      <div className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4 space-y-3">
        <div className="flex items-center gap-2">
          <RotateCcw className="w-4 h-4 text-blue-400" />
          <p className="text-sm font-medium text-white">Rotate credential</p>
        </div>
        <p className="text-xs text-gray-500">
          Generate a new connector credential. The old credential is immediately revoked.
          Update <code className="text-blue-300">VANTAGE_CONNECTOR_CREDENTIAL</code> in your connector environment and restart it.
        </p>
        {newCred && (
          <div className="bg-gray-900 border border-gray-700 rounded-lg p-3">
            <p className="text-xs text-amber-300 mb-1 font-medium">New credential — save this now. It will not be shown again.</p>
            <div className="flex items-center gap-2 font-mono text-xs text-gray-300 break-all">
              {newCred}
              <CopyBtn text={newCred} />
            </div>
          </div>
        )}
        <button
          onClick={rotateCred}
          disabled={rotating || connector.status === 'revoked'}
          className="flex items-center gap-2 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm rounded-lg transition-colors"
        >
          {rotating ? <Loader2 className="w-4 h-4 animate-spin" /> : <RotateCcw className="w-4 h-4" />}
          Rotate credential
        </button>
      </div>

      {/* Soft disconnect */}
      {connector.online && (
        <div className="bg-gray-800/40 border border-gray-700/60 rounded-xl p-4 space-y-3">
          <div className="flex items-center gap-2">
            <PowerOff className="w-4 h-4 text-amber-400" />
            <p className="text-sm font-medium text-white">Disconnect</p>
          </div>
          <p className="text-xs text-gray-500">
            Temporarily close the WebSocket session. The connector will attempt to reconnect automatically.
          </p>
          <button
            onClick={disconnect}
            disabled={disconnecting}
            className="flex items-center gap-2 px-3 py-1.5 bg-amber-600/80 hover:bg-amber-500 disabled:opacity-50 text-white text-sm rounded-lg transition-colors"
          >
            {disconnecting ? <Loader2 className="w-4 h-4 animate-spin" /> : <PowerOff className="w-4 h-4" />}
            Disconnect
          </button>
        </div>
      )}

      {/* Revocation */}
      {connector.status !== 'revoked' && (
        <div className="bg-red-500/5 border border-red-500/20 rounded-xl p-4 space-y-3">
          <div className="flex items-center gap-2">
            <Trash2 className="w-4 h-4 text-red-400" />
            <p className="text-sm font-medium text-white">Revoke connector</p>
          </div>
          <p className="text-xs text-gray-500">
            Permanently revoke this connector. Its credential is invalidated, all pending queries are
            cancelled, and it cannot reconnect. Remove or disable the connector process from your infrastructure.
          </p>
          {!confirmRevoke ? (
            <button
              onClick={() => setConfirmRevoke(true)}
              className="px-3 py-1.5 bg-red-700/70 hover:bg-red-600 text-white text-sm rounded-lg transition-colors"
            >
              Revoke connector…
            </button>
          ) : (
            <div className="flex items-center gap-3">
              <span className="text-sm text-red-300">Are you sure? This cannot be undone.</span>
              <button
                onClick={revoke}
                disabled={revoking}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-red-600 hover:bg-red-500 disabled:opacity-50 text-white text-sm rounded-lg transition-colors"
              >
                {revoking ? <Loader2 className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
                Yes, revoke permanently
              </button>
              <button onClick={() => setConfirmRevoke(false)} className="text-sm text-gray-400 hover:text-white">
                Cancel
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
