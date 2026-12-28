import { ErrorBoundary } from './components/ErrorBoundary';
import React, { useState, useEffect, lazy, Suspense } from 'react';
import { Menu, Loader2 } from 'lucide-react';
import { Sidebar } from './components/Sidebar';
// ── Always-needed (auth flow + shell) ────────────────────────────────────────
import { AuthPage, OrgRegisterForm } from './components/AuthPage';
import { LandingPage } from './components/LandingPage';
import { SetupWizard } from './components/SetupWizard';
import { UpdateBanner } from './components/UpdateBanner';
import { TrialBanner } from './components/TrialBanner';
import { OfflineBanner } from './components/OfflineBanner';
import { SharedView } from './components/SharedView';
import { EmbedView } from './components/EmbedView';
import { SharedDashboard } from './components/SharedDashboard';

// ── Lazy-loaded feature views ─────────────────────────────────────────────────
// After a new deploy, an open tab still points at old hashed chunks that no longer exist.
// Reload once to pick up the new index.html instead of crashing the app.
const RELOAD_KEY = 'vela_chunk_reload';
function loadWithReload<M>(loader: () => Promise<M>): Promise<M> {
  return loader().catch((err) => {
    let already = false;
    try { already = sessionStorage.getItem(RELOAD_KEY) === '1'; sessionStorage.setItem(RELOAD_KEY, '1'); } catch { /* ignore */ }
    if (!already) { window.location.reload(); return new Promise<M>(() => {}); }
    throw err;
  });
}
try { window.addEventListener('load', () => setTimeout(() => sessionStorage.removeItem(RELOAD_KEY), 5000)); } catch { /* ignore */ }

const lazy_ = <T extends React.ComponentType<any>>(
  loader: () => Promise<{ [k: string]: T }>
, name: string) =>
  lazy(() => loadWithReload(loader).then(m => ({ default: m[name] as T })));

const Dashboard           = lazy_(() => import('./components/Dashboard'),           'Dashboard');
const DatabaseConfig      = lazy_(() => import('./components/DatabaseConfig'),      'DatabaseConfig');
const FileImport          = lazy_(() => import('./components/FileImport'),          'FileImport');
const QueryInterface      = lazy_(() => import('./components/QueryInterface'),      'QueryInterface');
const Reports             = lazy_(() => import('./components/Reports'),             'Reports');
const ScheduledReports    = lazy_(() => import('./components/ScheduledReports'),    'ScheduledReports');
const DataTransformation  = lazy_(() => import('./components/DataTransformation'),  'DataTransformation');
const AdvancedAnalytics   = lazy_(() => import('./components/AdvancedAnalytics'),   'AdvancedAnalytics');
const RealTimeStreaming    = lazy_(() => import('./components/RealTimeStreaming'),   'RealTimeStreaming');
const DataManagement      = lazy_(() => import('./components/DataManagement'),      'DataManagement');
const TableExplorer       = lazy_(() => import('./components/TableExplorer'),      'TableExplorer');
const BrandingSettings    = lazy_(() => import('./components/BrandingSettings'),   'BrandingSettings');
const Insights            = lazy_(() => import('./components/Insights'),           'Insights');
const AlertsManager       = lazy_(() => import('./components/AlertsManager'),      'AlertsManager');
const DashboardsView      = lazy_(() => import('./components/DashboardsView'),     'DashboardsView');
const DataProfiler        = lazy_(() => import('./components/DataProfiler'),       'DataProfiler');
const AdminPanel          = lazy_(() => import('./components/AdminPanel'),         'AdminPanel');
const AboutPage           = lazy_(() => import('./components/AboutPage'),          'AboutPage');
const Integrations        = lazy_(() => import('./components/Integrations'),       'Integrations');
const UsageAnalytics      = lazy_(() => import('./components/UsageAnalytics'),     'UsageAnalytics');
const QueryHistoryBrowser = lazy_(() => import('./components/QueryHistoryBrowser'),'QueryHistoryBrowser');
const QueryTemplatesLibrary = lazy_(() => import('./components/QueryTemplatesLibrary'), 'QueryTemplatesLibrary');
const GoogleSheetsSync    = lazy_(() => import('./components/GoogleSheetsSync'),   'GoogleSheetsSync');
const SchemaDiagram       = lazy_(() => import('./components/SchemaDiagram'),      'SchemaDiagram');
const TwoFactorSettings   = lazy_(() => import('./components/TwoFactorSettings'),  'TwoFactorSettings');
const ChangePasswordCard  = lazy_(() => import('./components/TwoFactorSettings'),  'ChangePasswordCard');
const DataPermissions     = lazy_(() => import('./components/DataPermissions'),    'DataPermissions');
const DataCatalog         = lazy_(() => import('./components/DataCatalog'),        'DataCatalog');
const AuditTrail          = lazy_(() => import('./components/AuditTrail'),         'AuditTrail');
const SSOConfig           = lazy_(() => import('./components/SSOConfig'),          'SSOConfig');
const CloudStorageSettings = lazy_(() => import('./components/CloudStorageSettings'), 'CloudStorageSettings');
const DataQualityMonitor  = lazy_(() => import('./components/DataQualityMonitor'), 'DataQualityMonitor');
const NotebookView        = lazy_(() => import('./components/NotebookView'),       'NotebookView');
const DataAccessManager   = lazy_(() => import('./components/DataAccessManager'),  'DataAccessManager');
const BusinessProfileSetup = lazy_(() => import('./components/BusinessProfileSetup'), 'BusinessProfileSetup');
const NotificationCenter  = lazy(() => import('./components/NotificationCenter').then(m => ({ default: m.default })));
const ApiKeyManager       = lazy_(() => import('./components/ApiKeyManager'),      'ApiKeyManager');
const BIOverview          = lazy_(() => import('./components/BIOverview'),         'BIOverview');
const KnowledgeHub        = lazy_(() => import('./components/KnowledgeHub'),       'KnowledgeHub');
const InvestigationsCenter = lazy_(() => import('./components/InvestigationsCenter'), 'InvestigationsCenter');
const RecommendationsCenter = lazy_(() => import('./components/RecommendationsCenter'), 'RecommendationsCenter');
import { api, clearSession, getApiKey, getAccessToken, isDesktopMode } from '../lib/api';
import { BackupPanel } from './components/BackupPanel';
import { secureStorage } from '../lib/secureStorage';
import { getLicenseManager, type LicenseManager } from '../lib/license';


/** Tabbed wrapper for the 'management' view: Table Explorer + Data Manager */
function ManagementView({ apiKey, onConfigured, user }: { apiKey: string; onConfigured: () => void; user: any }) {
  const [tab, setTab] = useState<'explorer' | 'manager'>('explorer');
  return (
    <div className="flex flex-col h-full">
      {/* Tab bar */}
      <div className="flex border-b border-gray-200 bg-white px-6 pt-4 gap-1 shrink-0">
        {([
          { id: 'explorer', label: 'Table Explorer' },
          { id: 'manager',  label: 'Data Manager'  },
        ] as const).map(t => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`px-4 py-2 text-sm font-medium rounded-t-lg border-b-2 transition-colors ${
              tab === t.id
                ? 'border-blue-500 text-blue-600 bg-blue-50'
                : 'border-transparent text-gray-500 hover:text-gray-700 hover:bg-gray-50'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {/* Tab content */}
      <div className="flex-1 overflow-hidden">
        {tab === 'explorer' && <TableExplorer />}
        {tab === 'manager'  && <DataManagement apiKey={apiKey} onConfigured={onConfigured} user={user} />}
      </div>
    </div>
  );
}

/** Decode JWT payload without verifying signature (client-side only) */
function decodeJwtPayload(token: string): any {
  try {
    const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(base64));
  } catch { return null; }
}

/** Returns true if the token is expired or expires within 30 seconds */
function isTokenExpiredOrExpiring(token: string | null): boolean {
  if (!token) return true;
  const payload = decodeJwtPayload(token);
  if (!payload?.exp) return true;
  return payload.exp * 1000 < Date.now() + 30_000;
}

type View = 'dashboard' | 'database' | 'management' | 'import' | 'query' | 'reports' |
  'scheduled' | 'transform' | 'analytics' | 'streaming' | 'settings' | 'branding' |
  'insights' | 'alerts' | 'boards' | 'profiler' | 'about' | 'admin' | 'integrations' | 'billing' |
  'history' | 'templates' | 'schema' | 'sheets' | 'security' | 'permissions' | 'audit' | 'sso' | 'cloud-storage' | 'catalog' | 'quality' | 'notebook' | 'data-access' | 'business-profile' | 'setup' | 'api-keys' |
  'bi-overview' | 'investigations' | 'recommendations' | 'knowledge' | 'backup';

// What unauthenticated visitors see
type PublicScreen = 'landing' | 'auth' | 'about';

interface Branding {
  org_name: string;
  tagline: string;
  primary_color: string;
  logo_url: string;
}

const DEFAULT_BRANDING: Branding = {
  org_name: 'Vela',
  tagline: 'AI Analytics',
  primary_color: '#3D8EFF',
  logo_url: '',
};

export default function App() {
  const [currentView, setCurrentView] = useState<View>('dashboard');
  const [initialQuery, setInitialQuery] = useState<string | null>(null);
  const [joinToTransform, setJoinToTransform] = useState<{
    leftTable: string; rightTable: string; leftKey: string; rightKey: string; joinType: string;
  } | undefined>(undefined);
  const [publicScreen, setPublicScreen] = useState<PublicScreen>('landing');
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [createOrgOpen, setCreateOrgOpen] = useState(false);

  const [apiKey, setApiKey] = useState<string | null>(getApiKey());
  const [accessToken, setAccessToken] = useState<string | null>(getAccessToken());
  const [user, setUser] = useState<any>(() => {
    try {
      const saved = secureStorage.getItem('vela_user') ?? localStorage.getItem('vela_user');
      return saved ? JSON.parse(saved) : null;
    } catch { return null; }
  });

  /**
   * True only for organisation admins (owner/admin role AND org_id set).
   * Individual accounts (org_id = null) and employees must NOT see the
   * ten org-admin-only views — they get <AccessDenied> instead (spec §5).
   */
  const isOrgAdmin = !!(
    user?.org_id &&
    ['owner', 'admin'].includes(user?.role ?? '')
  );

  const [isConfigured, setIsConfigured] = useState(false);
  const [unseenCount, setUnseenCount] = useState(0);
  const [unseenAlertCount, setUnseenAlertCount] = useState(0);
  const [branding, setBranding] = useState<Branding>(() => {
    try {
      const saved = localStorage.getItem('vela_branding');
      if (saved) return { ...DEFAULT_BRANDING, ...JSON.parse(saved) };
    } catch { /* ignore */ }
    return DEFAULT_BRANDING;
  });

  // Update status for sidebar version label
  const [updateStatus, setUpdateStatus] = useState<{ update_available: boolean; current_version: string } | null>(null);

  // Desktop mode state
  const desktop = isDesktopMode();
  const [desktopReady, setDesktopReady] = useState(!desktop); // web mode is always ready
  const [license, setLicense] = useState<LicenseManager | null>(desktop ? getLicenseManager() : null);

  // Desktop mode: wait for backend to be ready, then auto-login
  useEffect(() => {
    if (!desktop) return;

    let cancelled = false;
    const checkBackend = async () => {
      for (let i = 0; i < 30; i++) {
        if (cancelled) return;
        try {
          const res = await fetch(`${window.__VELA_API_URL__ || 'http://127.0.0.1:8000'}/health`);
          if (res.ok) {
            // Auto-create desktop session (no login needed)
            if (!getApiKey()) {
              secureStorage.setItem('vela_api_key', 'desktop-local');
              secureStorage.setItem('vela_access_token', 'desktop-local');
              localStorage.setItem('vela_user', JSON.stringify({
                display_name: 'Desktop User',
                email: 'desktop@local',
                is_superuser: true,
                role: 'superuser',
              }));
              setApiKey('desktop-local');
              setAccessToken('desktop-local');
              setUser({ display_name: 'Desktop User', email: 'desktop@local', is_superuser: true, role: 'superuser' });
            }
            setDesktopReady(true);
            return;
          }
        } catch { /* backend not ready yet */ }
        await new Promise(r => setTimeout(r, 2000));
      }
      // Backend never came up
      setDesktopReady(true);
    };
    checkBackend();
    return () => { cancelled = true; };
  }, [desktop]);

  // Check for invite_token / reset_token on load and route to AuthPage if necessary
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('invite_token') || params.get('reset_token') || params.get('verify_token')
        || (window.location.pathname.startsWith('/accept-invite') && params.get('token'))) {
      setPublicScreen('auth');
    }
  }, []);

  // apiKey is an org-level identifier — individual users have none.
  // accessToken (JWT) is the real auth credential and is sufficient on its own.
  const isAuthenticated = desktop ? desktopReady : !!accessToken;

  // Proactively refresh token on startup if it's expired or nearly expired
  useEffect(() => {
    if (!accessToken) return;
    if (!isTokenExpiredOrExpiring(accessToken)) return;

    const refreshToken = secureStorage.getItem('vela_refresh_token');
    if (!refreshToken) return;

    console.log('[App] Access token expired on startup — proactively refreshing...');
    fetch(`${(window as any).__VELA_API_URL__ || (import.meta as any).env?.VITE_API_URL || 'http://localhost:8000'}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then((data) => {
        if (data.access_token) {
          secureStorage.setItem('vela_access_token', data.access_token);
          setAccessToken(data.access_token);
          console.log('[App] Token refreshed proactively at startup.');
        }
      })
      .catch(() => {
        console.warn('[App] Startup token refresh failed — logging out.');
        clearSession();
        setApiKey(null);
        setAccessToken(null);
        setUser(null);
        setPublicScreen('landing');
      });
  }, []); // run once on mount

  // Check if org has a database configured.
  useEffect(() => {
    if (!isAuthenticated) return;
    api.get('/tables')
      .then(() => setIsConfigured(true))
      .catch(() => setIsConfigured(false));
  }, [isAuthenticated]);

  // Fetch branding from API on load
  useEffect(() => {
    if (!isAuthenticated) return;
    api.get<Branding>('/branding')
      .then((data) => {
        const resolved = { ...data, logo_url: api.resolveUrl(data.logo_url) };
        setBranding(resolved);
        localStorage.setItem('vela_branding', JSON.stringify(resolved));
      })
      .catch(() => { /* keep localStorage fallback */ });
  }, [isAuthenticated]);

  // Recover user profile if missing from localStorage on load
  useEffect(() => {
    if (!isAuthenticated || user) return;
    api.get('/auth/me')
      .then((data) => {
        setUser(data);
        localStorage.setItem('vela_user', JSON.stringify(data)); // non-sensitive profile data
      })
      .catch((err) => {
        console.error('[App] Failed to recover user profile:', err);
      });
  }, [isAuthenticated, user]);

  // Poll unseen insights count every 30s — lightweight endpoint, no insight data fetched
  useEffect(() => {
    if (!isAuthenticated) return;
    const fetchCount = () =>
      api.get<{ count: number }>('/insights/unseen-count')
        .then((data) => setUnseenCount(data.count ?? 0))
        .catch(() => { });

    fetchCount();
    const interval = setInterval(fetchCount, 30_000);
    return () => clearInterval(interval);
  }, [isAuthenticated]);

  // Poll unseen alert count every 60s
  useEffect(() => {
    if (!isAuthenticated || !isConfigured) return;
    const fetchAlertCount = () =>
      api.get<{ count: number }>('/alerts/unseen-count')
        .then((data) => setUnseenAlertCount(data.count ?? 0))
        .catch(() => { });
    fetchAlertCount();
    const interval = setInterval(fetchAlertCount, 60_000);
    return () => clearInterval(interval);
  }, [isAuthenticated, isConfigured]);

  // Fetch update status for sidebar version label (superuser only)
  useEffect(() => {
    if (!isAuthenticated || !user?.is_superuser) return;
    const fetchUpdate = () =>
      api.get<{ update_available: boolean; current_version: string }>('/admin/updates/status')
        .then(setUpdateStatus)
        .catch(() => { });
    fetchUpdate();
    const interval = setInterval(fetchUpdate, 30 * 60 * 1000);
    return () => clearInterval(interval);
  }, [isAuthenticated, user?.is_superuser]);

  const handleLoginSuccess = (key: string, access: string, refresh: string, userData: any) => {
    // Merge top-level workspace fields into the user object so components
    // (e.g. WorkspaceSwitcher) can access them without JWT decoding.
    const enriched = {
      ...userData,
      workspace_id:        userData.workspace_id        ?? userData.active_workspace_id ?? null,
      active_workspace_id: userData.active_workspace_id ?? userData.workspace_id        ?? null,
    };
    setApiKey(key);
    setAccessToken(access);
    setUser(enriched);
    secureStorage.setItem('vela_api_key', key);
    secureStorage.setItem('vela_access_token', access);
    secureStorage.setItem('vela_refresh_token', refresh);
    localStorage.setItem('vela_user', JSON.stringify(enriched)); // non-sensitive profile data
  };

  const handleLogout = async () => {
    try {
      const refresh = secureStorage.getItem('vela_refresh_token');
      if (refresh) {
        await api.post(`/auth/logout?refresh_token=${encodeURIComponent(refresh)}`);
      }
    } catch (e) {
      console.error('Logout error', e);
    }
    clearSession();
    setApiKey(null);
    setAccessToken(null);
    setUser(null);
    setPublicScreen('landing');
  };

  // ── Desktop loading screen ──────────────────────────────────────────────
  if (desktop && !desktopReady) {
    return (
      <div className="flex items-center justify-center h-screen bg-slate-900">
        <div className="text-center space-y-4">
          <Loader2 size={48} className="animate-spin text-blue-500 mx-auto" />
          <h2 className="text-xl font-semibold text-white">Vela</h2>
          <p className="text-slate-400">Connecting to backend...</p>
        </div>
      </div>
    );
  }

  // ── Public shared-report viewer (no auth required) ───────────────────
  const sharedMatch = window.location.pathname.match(/^\/shared\/([^/?#]+)/);
  if (sharedMatch) {
    return <SharedView reportId={sharedMatch[1]} />;
  }

  // ── Public shared-dashboard viewer (no auth required) ────────────────
  const sharedDashMatch = window.location.pathname.match(/^\/dashboards\/shared\/([^/?#]+)/);
  if (sharedDashMatch) {
    return <SharedDashboard token={sharedDashMatch[1]} />;
  }

  // ── Embed views (no auth, no chrome — designed for iframes) ───────────
  const embedCardMatch = window.location.pathname.match(/^\/embed\/card\/([^/?#]+)/);
  if (embedCardMatch) {
    return <EmbedView mode="card" token={embedCardMatch[1]} />;
  }
  const embedDashMatch = window.location.pathname.match(/^\/embed\/dashboard\/([^/?#]+)/);
  if (embedDashMatch) {
    return <EmbedView mode="dashboard" token={embedDashMatch[1]} />;
  }

  // ── Unauthenticated routing (web mode only) ────────────────────────────
  if (!isAuthenticated) {
    if (publicScreen === 'about') {
      return <AboutPage />;
    }
    if (publicScreen === 'auth') {
      return (
        <AuthPage
          onLoginSuccess={handleLoginSuccess}
          existingKey={apiKey || undefined}
        />
      );
    }
    return <LandingPage onGetStarted={() => setPublicScreen('auth')} />;
  }

  // ── Authenticated app ────────────────────────────────────────────────────
  return (
    <div className="flex h-screen bg-gray-50 overflow-hidden">
      {/* Sidebar Overlay for Mobile */}
      {isSidebarOpen && (
        <div
          className="fixed inset-0 bg-black/50 z-40 lg:hidden backdrop-blur-sm"
          onClick={() => setIsSidebarOpen(false)}
        />
      )}

      {/* Sidebar - Drawer on Mobile, Fixed on Desktop */}
      <div className={`
        fixed inset-y-0 left-0 z-50 transform lg:relative lg:translate-x-0 transition-transform duration-300 ease-in-out
        ${isSidebarOpen ? 'translate-x-0' : '-translate-x-full'}
      `}>
        <Sidebar
          currentView={currentView}
          onNavigate={(view) => {
            setCurrentView(view as View);
            setIsSidebarOpen(false); // Close sidebar on navigation on mobile
            // Mark alert history as seen when the user opens the Alerts view
            if (view === 'alerts' && unseenAlertCount > 0) {
              api.post('/alerts/history/mark-seen').catch(() => { });
              setUnseenAlertCount(0);
            }
          }}
          isConfigured={isConfigured}
          branding={branding}
          unseenInsights={unseenCount}
          unseenAlerts={unseenAlertCount}
          user={user}
          onLogout={handleLogout}
          onClose={() => setIsSidebarOpen(false)}
          onCreateOrg={() => setCreateOrgOpen(true)}
          updateAvailable={updateStatus?.update_available}
          currentVersion={updateStatus?.current_version}
        />
      </div>

      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Mobile Header */}
        <header className="lg:hidden bg-white border-b border-gray-200 px-4 py-3 flex items-center justify-between shrink-0">
          <div className="flex items-center gap-2">
            <button
              onClick={() => setIsSidebarOpen(true)}
              className="p-2 -ml-2 text-gray-600 hover:bg-gray-100 rounded-lg transition-colors"
            >
              <Menu size={24} />
            </button>
            <div className="flex items-center gap-2">
              <div
                className="size-8 rounded-lg flex items-center justify-center text-white text-xs font-bold overflow-hidden"
                style={{ backgroundColor: branding.primary_color }}
              >
                {branding.logo_url ? (
                  <img src={api.resolveUrl(branding.logo_url)} alt="Logo" className="w-full h-full object-cover" />
                ) : (
                  branding.org_name.charAt(0)
                )}
              </div>
              <span className="font-bold text-gray-900 truncate max-w-[150px]">{branding.org_name}</span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {apiKey && (
              <NotificationCenter
                apiKey={apiKey}
                onNavigate={(view) => setCurrentView(view as View)}
              />
            )}
            {unseenCount > 0 && (
              <div className="size-2 bg-blue-600 rounded-full animate-pulse" />
            )}
            <div className="size-8 bg-gray-100 rounded-full flex items-center justify-center text-gray-500 border border-gray-200">
              {user?.display_name?.charAt(0) || <Menu size={16} />}
            </div>
          </div>
        </header>

        {/* Desktop notification bell — hidden on mobile (mobile header has its own) */}
        {apiKey && (
          <div className="hidden lg:flex items-center justify-end px-4 py-2 border-b border-gray-100 bg-white shrink-0">
            <NotificationCenter
              apiKey={apiKey}
              onNavigate={(view) => setCurrentView(view as View)}
            />
          </div>
        )}

        {/* Update notification banner (superuser only — web + desktop) */}
        <UpdateBanner user={user} desktop={desktop} />

        {/* Offline / LLM-unreachable banner (authenticated users, desktop + web) */}
        <OfflineBanner desktop={desktop} />

        {/* Desktop: trial/license banner */}
        {desktop && license && (
          <TrialBanner license={license} onLicenseChange={() => setLicense(getLicenseManager())} />
        )}

        {/* Beta version notice for unsigned desktop builds */}
        {desktop && (
          <div className="bg-amber-50 border-b border-amber-200 px-4 py-2 text-center text-sm text-amber-800 shrink-0">
            <span className="font-medium">Beta Preview</span> — This is an unsigned beta version of Vela Desktop for testing purposes.
          </div>
        )}

        <main className="flex-1 overflow-auto">
          <ErrorBoundary resetKey={currentView}>
          <Suspense fallback={<div className="flex-1 flex items-center justify-center h-full"><Loader2 className="size-8 animate-spin text-indigo-400" /></div>}>
          {currentView === 'dashboard' && (
            <Dashboard
              onNavigate={(view, query) => {
                setCurrentView(view as View);
                if (query) setInitialQuery(query);
              }}
              isConfigured={isConfigured}
            />
          )}
          {currentView === 'database' && (
            <DatabaseConfig
              apiKey={apiKey!}
              onConfigured={() => setIsConfigured(true)}
              onNavigate={(view) => setCurrentView(view as View)}
            />
          )}
          {currentView === 'management' && (
            <ManagementView apiKey={apiKey!} onConfigured={() => setIsConfigured(true)} user={user} />
          )}
          {currentView === 'import' && (
            <FileImport
              apiKey={apiKey!}
              onConfigured={() => setIsConfigured(true)}
              onQueryClick={(query) => {
                setInitialQuery(query);
                setCurrentView('query');
              }}
            />
          )}
          {currentView === 'query' && (
            <QueryInterface
              apiKey={apiKey!}
              initialQuery={initialQuery || undefined}
              onQueryProcessed={() => setInitialQuery(null)}
              onNavigate={(view, query) => {
                if (query) setInitialQuery(query);
                setCurrentView(view as View);
              }}
              user={user}
            />
          )}
          {currentView === 'reports' && <Reports apiKey={apiKey!} />}
          {currentView === 'scheduled' && (
            isOrgAdmin
              ? (!desktop || !license || license.hasFeature('scheduled_reports') ? <ScheduledReports apiKey={apiKey!} /> : <FeatureLockedMessage feature="Scheduled Reports" />)
              : <AccessDenied view="Scheduled Reports" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'transform' && (!desktop || !license || license.hasFeature('data_transformations')
            ? <DataTransformation apiKey={apiKey!} initialJoin={joinToTransform} />
            : <FeatureLockedMessage feature="Data Transformations" />)}
          {currentView === 'analytics' && (!desktop || !license || license.hasFeature('advanced_analytics') ? <AdvancedAnalytics apiKey={apiKey!} /> : <FeatureLockedMessage feature="Advanced Analytics" />)}
          {currentView === 'streaming' && <RealTimeStreaming apiKey={apiKey!} />}
          {currentView === 'insights' && (!desktop || !license || license.hasFeature('insights') ? <Insights /> : <FeatureLockedMessage feature="Insights" />)}
          {currentView === 'bi-overview' && <BIOverview onNavigate={(v) => setCurrentView(v as View)} />}
          {currentView === 'investigations' && <InvestigationsCenter />}
          {currentView === 'knowledge' && <KnowledgeHub onAsk={(q) => { setInitialQuery(q); setCurrentView('query'); }} />}
          {currentView === 'recommendations' && <RecommendationsCenter />}
          {currentView === 'alerts' && <AlertsManager apiKey={apiKey!} />}
          {currentView === 'boards' && <DashboardsView apiKey={apiKey!} user={user} />}
          {currentView === 'profiler' && <DataProfiler apiKey={apiKey!} />}
          {currentView === 'about' && <AboutPage />}
          {currentView === 'history' && (
            <QueryHistoryBrowser
              onRerunQuery={(query) => {
                setInitialQuery(query);
                setCurrentView('query');
              }}
            />
          )}
          {currentView === 'templates' && (
            <QueryTemplatesLibrary
              onRunQuery={(query) => {
                setInitialQuery(query);
                setCurrentView('query');
              }}
            />
          )}
          {currentView === 'sheets' && (
            <GoogleSheetsSync
              initialQuery={initialQuery || undefined}
            />
          )}
          {currentView === 'schema' && (
            <SchemaDiagram
              onRunQuery={(query) => {
                setInitialQuery(query);
                setCurrentView('query');
              }}
              onSendToTransform={(joinConfig) => {
                setJoinToTransform(joinConfig);
                setCurrentView('transform');
              }}
              onNavigate={(view) => setCurrentView(view as any)}
            />
          )}
          {currentView === 'admin' && (
            isOrgAdmin || user?.is_superuser
              ? (!desktop || !license || license.hasFeature('admin_panel') ? <AdminPanel /> : <FeatureLockedMessage feature="Admin Panel" />)
              : <AccessDenied view="Admin Console" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'backup' && <BackupPanel />}
          {currentView === 'branding' && (
            isOrgAdmin
              ? <BrandingSettings onBrandingChange={(b) => setBranding(b)} />
              : <AccessDenied view="Branding" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'settings' && (
            isOrgAdmin
              ? <AuthPage onLoginSuccess={() => {}} existingKey={apiKey} isSettingsMode={true} user={user} />
              : <AccessDenied view="Invite Members" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'setup' && (
            <SetupWizard
              onComplete={() => {
                setCurrentView('dashboard');
                window.location.reload();
              }}
            />
          )}
          {currentView === 'security' && (
            <div className="p-8 max-w-2xl mx-auto">
              <TwoFactorSettings />
              <ChangePasswordCard />
            </div>
          )}
          {currentView === 'catalog' && <DataCatalog onNavigate={(view) => setCurrentView(view as any)} onAsk={(q) => { setInitialQuery(q); setCurrentView('query'); }} />}
          {currentView === 'permissions' && <DataPermissions />}
          {currentView === 'audit' && (
            isOrgAdmin
              ? <AuditTrail />
              : <AccessDenied view="Audit Trail" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'sso' && (
            isOrgAdmin
              ? <SSOConfig />
              : <AccessDenied view="SSO / SAML" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'cloud-storage' && (
            isOrgAdmin
              ? <div className="p-8 max-w-3xl mx-auto"><CloudStorageSettings /></div>
              : <AccessDenied view="Cloud Storage" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'integrations' && (!desktop || !license || license.hasFeature('integrations') ? <Integrations /> : <FeatureLockedMessage feature="Integrations" />)}
          {currentView === 'billing' && (
            isOrgAdmin
              ? <UsageAnalytics />
              : <AccessDenied view="Usage & Billing" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'quality' && <DataQualityMonitor apiKey={apiKey!} />}
          {currentView === 'notebook' && <NotebookView apiKey={apiKey!} />}
          {currentView === 'data-access' && (
            isOrgAdmin
              ? <DataAccessManager />
              : <AccessDenied view="Access Requests" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'business-profile' && (
            isOrgAdmin
              ? <BusinessProfileSetup inline onSaved={() => {}} />
              : <AccessDenied view="Business Profile" onNavigate={(v) => setCurrentView(v as View)} />
          )}
          {currentView === 'api-keys' && <ApiKeyManager />}
          </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      {/* Create Organisation modal — available to individual users from workspace switcher */}
      {createOrgOpen && (
        <CreateOrgModal
          onClose={() => setCreateOrgOpen(false)}
          onLoginSuccess={(key, access, refresh, userData) => {
            handleLoginSuccess(key, access, refresh, userData);
            setCreateOrgOpen(false);
            window.location.reload();
          }}
        />
      )}
    </div>
  );
}

// ── Access Denied — shown when an employee tries to reach an admin-only view ──

function AccessDenied({ view, onNavigate }: { view: string; onNavigate?: (v: string) => void }) {
  return (
    <div className="flex flex-col items-center justify-center h-full min-h-[60vh] gap-6 p-8 text-center">
      <div className="size-20 rounded-full bg-red-50 flex items-center justify-center">
        <svg className="size-10 text-red-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
          <path strokeLinecap="round" strokeLinejoin="round"
            d="M16.5 10.5V7.125a4.5 4.5 0 10-9 0V10.5M4.5 10.5h15M4.5 10.5a2.25 2.25 0 00-2.25 2.25v7.5A2.25 2.25 0 004.5 22.5h15a2.25 2.25 0 002.25-2.25v-7.5a2.25 2.25 0 00-2.25-2.25" />
        </svg>
      </div>
      <div>
        <h2 className="text-xl font-semibold text-slate-800 mb-2">Access Restricted</h2>
        <p className="text-slate-500 max-w-sm">
          <strong>{view}</strong> is only available to organisation administrators.
          Contact your administrator if you need access.
        </p>
      </div>
      {onNavigate && (
        <button
          onClick={() => onNavigate('dashboard')}
          className="px-5 py-2.5 rounded-xl bg-blue-600 text-white text-sm font-medium hover:bg-blue-700 transition-colors"
        >
          Go to Dashboard
        </button>
      )}
    </div>
  );
}

// ── Create Organisation modal ─────────────────────────────────────────────────

function CreateOrgModal({
  onClose,
  onLoginSuccess,
}: {
  onClose: () => void;
  onLoginSuccess: (key: string, access: string, refresh: string, user: any) => void;
}) {
  const [, setNewApiKey] = useState('');
  const [, setStep] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);

  return (
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="bg-white rounded-3xl shadow-2xl w-full max-w-md overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between px-6 pt-6 pb-2">
          <h2 className="text-lg font-bold text-slate-900">Create Organisation</h2>
          <button
            onClick={onClose}
            className="size-8 flex items-center justify-center rounded-xl text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-all"
          >
            ✕
          </button>
        </div>

        {error && (
          <div className="mx-6 mt-2 px-4 py-3 bg-red-50 border border-red-200 rounded-xl text-sm text-red-700">
            {error}
          </div>
        )}

        <div className="p-6 pt-3">
          <OrgRegisterForm
            setNewApiKey={setNewApiKey}
            setStep={setStep}
            setError={setError}
            isLoading={isLoading}
            setIsLoading={setIsLoading}
            onLoginSuccess={onLoginSuccess}
            onBack={onClose}
          />
        </div>
      </div>
    </div>
  );
}

// ── Feature locked placeholder for freemium tier ────────────────────────

function FeatureLockedMessage({ feature }: { feature: string }) {
  return (
    <div className="flex items-center justify-center h-full bg-gray-50">
      <div className="text-center space-y-4 max-w-md px-6">
        <div className="mx-auto w-16 h-16 bg-slate-100 rounded-2xl flex items-center justify-center">
          <svg className="w-8 h-8 text-slate-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z" />
          </svg>
        </div>
        <h3 className="text-lg font-semibold text-slate-900">{feature} — Premium Feature</h3>
        <p className="text-slate-500 text-sm">
          This feature is available with a Premium license. Enter your license key to unlock all features.
        </p>
      </div>
    </div>
  );
}