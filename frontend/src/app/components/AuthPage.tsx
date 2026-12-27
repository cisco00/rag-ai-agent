import { useState, useEffect } from 'react';
import {
    Building2, CheckCircle, Copy, AlertCircle, Mail, Lock,
    User, UserPlus, LogIn, ArrowRight, TrendingUp, Sparkles,
    ShieldCheck, Globe, Zap, Link as LinkIcon, Trash2, KeyRound, Loader2,
    ChevronLeft, Terminal
} from 'lucide-react';
import { api } from '../../lib/api';
import { secureStorage } from '../../lib/secureStorage';

// --- Shared Types ---

type AuthTab = 'login' | 'register' | 'invite' | 'forgot' | 'reset';

interface LoginFormProps {
    onLoginSuccess: (apiKey: string, accessToken: string, refreshToken: string, user: any) => void;
    setError: (err: string | null) => void;
    setActiveTab: (val: AuthTab) => void;
    isLoading: boolean;
    setIsLoading: (val: boolean) => void;
}

interface RegisterFormProps {
    setNewApiKey: (val: string) => void;
    setStep: (val: number) => void;
    setError: (err: string | null) => void;
    isLoading: boolean;
    setIsLoading: (val: boolean) => void;
}

interface InviteAcceptFormProps {
    inviteToken: string;
    setInviteToken: (val: string) => void;
    setActiveTab: (val: AuthTab) => void;
    setError: (err: string | null) => void;
    setSuccess: (msg: string | null) => void;
    isLoading: boolean;
    setIsLoading: (val: boolean) => void;
}

// --- Sub-components (outside to prevent re-creation on re-render) ---

const InputField = ({ icon: Icon, label, id, ...props }: any) => (
    <div className="space-y-1.5 group">
        <label htmlFor={id} className="text-[11px] font-bold text-slate-400 uppercase tracking-widest ml-1 group-focus-within:text-blue-500 transition-colors">
            {label}
        </label>
        <div className="relative">
            <div className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-400 group-focus-within:text-blue-500 transition-colors">
                <Icon size={18} />
            </div>
            <input
                {...props}
                id={id}
                className="w-full pl-11 pr-4 py-3 bg-white/50 backdrop-blur-sm border border-slate-200/60 rounded-xl focus:border-blue-500/50 focus:bg-white focus:ring-4 focus:ring-blue-500/5 outline-none text-slate-800 placeholder:text-slate-300 shadow-sm"
            />
        </div>
    </div>
);

function LoginForm({ onLoginSuccess, setError, setActiveTab, isLoading, setIsLoading }: LoginFormProps) {
    const [loginEmail, setLoginEmail] = useState('');
    const [loginPassword, setLoginPassword] = useState('');
    // Feature #9 — two-step TOTP flow
    const [totpRequired, setTotpRequired] = useState(false);
    const [totpCode, setTotpCode] = useState('');

    const handleLogin = async () => {
        if (!loginEmail.trim() || !loginPassword.trim()) {
            setError('Email and Password are required.');
            return;
        }
        if (totpRequired && totpCode.length !== 6) {
            setError('Enter the 6-digit code from your authenticator app.');
            return;
        }

        setIsLoading(true);
        setError(null);

        try {
            const authRes = await api.post<any>('/auth/login', {
                email: loginEmail,
                password: loginPassword,
                ...(totpRequired ? { totp_code: totpCode } : {}),
            });

            // Server signals that 2FA is required — show the TOTP step
            if (authRes.totp_required) {
                setTotpRequired(true);
                setIsLoading(false);
                return;
            }

            // Merge active_workspace_id (top-level) into the user object
            const userData = { ...(authRes.user || authRes), active_workspace_id: authRes.active_workspace_id };
            onLoginSuccess(authRes.api_key, authRes.access_token, authRes.refresh_token, userData);
        } catch (err: any) {
            setError(err.message || 'Login failed');
        } finally {
            setIsLoading(false);
        }
    };

    const handleSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        handleLogin();
    };

    /* ── TOTP verification step ─────────────────────────────────────── */
    if (totpRequired) {
        return (
            <form onSubmit={handleSubmit} className="space-y-6">
                <div className="flex items-center gap-3 p-4 bg-blue-50 border border-blue-200 rounded-2xl">
                    <ShieldCheck className="size-6 text-blue-600 shrink-0" />
                    <div>
                        <p className="text-sm font-bold text-blue-900">Two-Factor Authentication</p>
                        <p className="text-xs text-blue-700 mt-0.5">
                            Enter the code from your authenticator app to continue.
                        </p>
                    </div>
                </div>

                <div>
                    <label className="block text-sm font-semibold text-slate-700 mb-1.5">
                        Authenticator code
                    </label>
                    <input
                        type="text"
                        inputMode="numeric"
                        maxLength={6}
                        autoFocus
                        value={totpCode}
                        onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        placeholder="000000"
                        className="w-full px-4 py-4 border-2 border-slate-200 rounded-xl text-center text-3xl font-mono tracking-[0.6em] text-slate-800 focus:outline-none focus:border-blue-500 transition-colors"
                    />
                </div>

                <button
                    type="submit"
                    disabled={isLoading || totpCode.length !== 6}
                    className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-xl shadow-blue-500/20 transition-all disabled:opacity-50 active:scale-[0.98] flex items-center justify-center gap-2"
                >
                    {isLoading
                        ? <><Loader2 className="size-5 animate-spin" /> Verifying…</>
                        : <><KeyRound className="size-5" /> Verify &amp; Sign In</>
                    }
                </button>

                <button
                    type="button"
                    onClick={() => { setTotpRequired(false); setTotpCode(''); setError(null); }}
                    className="w-full text-sm text-slate-400 hover:text-slate-600 transition-colors"
                >
                    ← Use a different account
                </button>
            </form>
        );
    }

    return (
        <form onSubmit={handleSubmit} className="space-y-8">
            <div className="space-y-5">
                <InputField
                    id="login-email"
                    icon={Mail}
                    label="Work Email"
                    type="email"
                    value={loginEmail}
                    onChange={(e: any) => setLoginEmail(e.target.value)}
                    placeholder="name@company.com"
                />

                <InputField
                    id="login-password"
                    icon={Lock}
                    label="Password"
                    type="password"
                    value={loginPassword}
                    onChange={(e: any) => setLoginPassword(e.target.value)}
                    placeholder="••••••••"
                />
            </div>

            <div className="flex justify-end -mt-6">
                <button
                    type="button"
                    onClick={() => { setActiveTab('forgot'); setError(null); }}
                    className="text-[11px] font-bold text-slate-400 hover:text-blue-600 transition-colors uppercase tracking-widest"
                >
                    Forgot Password?
                </button>
            </div>

            <button
                type="submit"
                disabled={isLoading || !loginEmail.trim() || !loginPassword.trim()}
                className="w-full py-4.5 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all disabled:opacity-50 active:scale-[0.98] mt-2"
            >
                {isLoading ? 'AUTHENTICATING...' : 'SIGN IN'}
            </button>

            {/* SSO Login — only shown when an org_id can be inferred from URL params */}
            <SSOLoginButton />
        </form>
    );
}

function SSOLoginButton() {
    // The org_id can be passed as a URL query param (?org_id=1) for SSO-only orgs
    const params  = new URLSearchParams(window.location.search);
    const orgId   = params.get('org_id');
    const [ssoAvailable, setSsoAvailable] = useState(false);
    const [providerName, setProviderName] = useState('SSO');

    useEffect(() => {
        if (!orgId) return;
        // Quick check: fetch config (will fail gracefully if not enabled)
        fetch(`/sso/config`, {
            headers: { 'X-Org-Id': orgId },
        })
            .then(r => r.ok ? r.json() : null)
            .then(data => {
                if (data?.is_enabled) {
                    setSsoAvailable(true);
                    setProviderName(data.provider_name || 'SSO');
                }
            })
            .catch(() => {});
    }, [orgId]);

    if (!ssoAvailable || !orgId) return null;

    return (
        <>
            <div className="relative flex items-center my-2">
                <div className="flex-1 border-t border-slate-200" />
                <span className="px-3 text-xs text-slate-400 font-semibold">or</span>
                <div className="flex-1 border-t border-slate-200" />
            </div>
            <a
                href={`/auth/saml/${orgId}/login?relay_state=${encodeURIComponent(window.location.href)}`}
                className="flex items-center justify-center gap-2 w-full py-3 border-2 border-slate-200 rounded-2xl text-slate-700 font-bold hover:border-blue-400 hover:text-blue-700 transition-colors"
            >
                <KeyRound className="size-4" />
                Sign in with {providerName}
            </a>
        </>
    );
}

// ── Individual registration form ───────────────────────────────────────────────

function IndividualRegisterForm({ setError, isLoading, setIsLoading, onLoginSuccess, onBack, onSwitchToLogin }: {
    setError: (e: string | null) => void;
    isLoading: boolean;
    setIsLoading: (v: boolean) => void;
    onLoginSuccess?: any;
    onBack: () => void;
    onSwitchToLogin?: () => void;
}) {
    const [email, setEmail]           = useState('');
    const [password, setPassword]     = useState('');
    const [name, setName]             = useState('');
    const [alreadyExists, setAlreadyExists] = useState(false);

    const hasLength  = password.length >= 8;
    const hasSpecial = /[\d\W]/.test(password);
    const meetsRules = hasLength && hasSpecial;

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        setAlreadyExists(false);
        if (!email.trim() || !password.trim()) { setError('Email and password are required.'); return; }
        if (!meetsRules) { setError('Password must be at least 8 characters with a digit or special character.'); return; }
        setIsLoading(true); setError(null);
        try {
            const res = await api.post<any>('/workspaces/register-individual', {
                email, password, display_name: name || email.split('@')[0]
            });
            const apiKey = res.api_key || '';
            secureStorage.setItem('vela_access_token', res.access_token);
            secureStorage.setItem('vela_refresh_token', res.refresh_token);
            if (apiKey) secureStorage.setItem('vela_api_key', apiKey);
            const userData = { ...(res.user || res), active_workspace_id: res.active_workspace_id };
            localStorage.setItem('vela_user', JSON.stringify(userData));
            onLoginSuccess?.(apiKey, res.access_token, res.refresh_token, userData);
        } catch (err: any) {
            const msg: string = err.message || 'Registration failed.';
            if (msg.toLowerCase().includes('already exists')) {
                setAlreadyExists(true);
            }
            setError(msg);
        } finally {
            setIsLoading(false);
        }
    };

    return (
        <form onSubmit={handleSubmit} className="space-y-5">
            <button type="button" onClick={onBack} className="flex items-center gap-1 text-xs text-slate-400 hover:text-blue-600 transition-colors font-bold uppercase tracking-widest mb-2">
                <ChevronLeft size={14} /> Back
            </button>

            <div className="p-3 bg-blue-50/60 rounded-2xl border border-blue-100/50 flex gap-3 items-center">
                <User size={16} className="text-blue-500 shrink-0" />
                <p className="text-[11px] text-blue-700 font-semibold leading-tight">
                    Personal workspace · no organisation needed. You can create or join one later.
                </p>
            </div>

            <div className="space-y-4">
                <InputField id="i-name" icon={User} label="Display Name" value={name}
                    onChange={(e: any) => setName(e.target.value)} placeholder="Alex" />
                <InputField id="i-email" icon={Mail} label="Email" type="email" value={email}
                    onChange={(e: any) => { setEmail(e.target.value); setAlreadyExists(false); }} placeholder="you@example.com" />
                <div>
                    <InputField id="i-password" icon={Lock} label="Password" type="password" value={password}
                        onChange={(e: any) => setPassword(e.target.value)} placeholder="••••••••" />
                    <PasswordStrengthBar password={password} />
                </div>
            </div>

            <button type="submit" disabled={isLoading || !email.trim() || !meetsRules}
                className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all disabled:opacity-50 active:scale-[0.98]">
                {isLoading ? 'CREATING ACCOUNT…' : 'CREATE PERSONAL ACCOUNT'}
            </button>

            {alreadyExists && onSwitchToLogin && (
                <button
                    type="button"
                    onClick={onSwitchToLogin}
                    className="w-full py-3 border-2 border-blue-500 text-blue-600 hover:bg-blue-50 rounded-2xl font-bold text-sm transition-all flex items-center justify-center gap-2"
                >
                    <LogIn size={16} /> Log in with this email instead
                </button>
            )}
        </form>
    );
}

// ── Organisation registration form (existing multi-step flow) ─────────────────

export function OrgRegisterForm({ setNewApiKey, setStep: _setStep, setError, isLoading, setIsLoading, onLoginSuccess, onBack }: RegisterFormProps & { onLoginSuccess?: any; onBack: () => void }) {
    const [orgName, setOrgName]           = useState('');
    const [regEmail, setRegEmail]         = useState('');
    const [regPassword, setRegPassword]   = useState('');
    const [regDisplayName, setRegDisplayName] = useState('');
    // Domain verification state
    const [domainStep, setDomainStep]     = useState<'form' | 'dns' | 'verify'>('form');
    const [domain, setDomain]             = useState('');
    const [dnsRecord, setDnsRecord]       = useState<{ name: string; value: string } | null>(null);
    const [dnsVerified, setDnsVerified]   = useState(false);
    const [verifyLoading, setVerifyLoading] = useState(false);
    const [accessToken, setAccessToken]   = useState('');

    const handleRegister = async () => {
        if (!orgName.trim() || !regEmail.trim() || !regPassword.trim()) {
            setError('All fields are required.');
            return;
        }
        setIsLoading(true); setError(null);
        try {
            const orgRes = await api.post<{ api_key: string }>('/auth/register', {
                name: orgName, email: regEmail,
            });
            const apiKey = orgRes.api_key;
            secureStorage.setItem('vela_api_key', apiKey);
            setNewApiKey(apiKey);

            const authRes = await api.post<any>('/auth/register-first-user', {
                email: regEmail, password: regPassword,
                display_name: regDisplayName || regEmail.split('@')[0],
            });
            secureStorage.setItem('vela_access_token', authRes.access_token);
            secureStorage.setItem('vela_refresh_token', authRes.refresh_token);
            localStorage.setItem('vela_user', JSON.stringify(authRes.user || authRes));
            setAccessToken(authRes.access_token);

            // If domain provided, start DNS verification; otherwise go straight in
            if (domain.trim()) {
                try {
                    const dnsRes = await api.post<any>('/workspaces/org/initiate-domain', { domain }, {
                        headers: { Authorization: `Bearer ${authRes.access_token}` }
                    });
                    setDnsRecord({ name: dnsRes.txt_record_name, value: dnsRes.txt_record_value });
                    setDomainStep('dns');
                } catch {
                    // DNS initiation failed — just log in
                    onLoginSuccess?.(apiKey, authRes.access_token, authRes.refresh_token, authRes.user || authRes);
                }
            } else {
                onLoginSuccess?.(apiKey, authRes.access_token, authRes.refresh_token, authRes.user || authRes);
            }
        } catch (err: any) {
            setError(err.message || 'Registration failed.');
        } finally {
            setIsLoading(false);
        }
    };

    const handleVerifyDomain = async () => {
        setVerifyLoading(true); setError(null);
        try {
            const res = await api.post<{ verified: boolean }>('/workspaces/org/verify-domain', { domain }, {
                headers: { Authorization: `Bearer ${accessToken}` }
            });
            if (res.verified) {
                setDnsVerified(true);
                setDomainStep('verify');
                // Create the org workspace
                await api.post<any>('/workspaces/org/create', { org_name: orgName, domain }, {
                    headers: { Authorization: `Bearer ${accessToken}` }
                });
            } else {
                setError('DNS record not found yet. It can take up to 48 hours to propagate.');
            }
        } catch (err: any) {
            setError(err.message || 'Verification failed.');
        } finally {
            setVerifyLoading(false);
        }
    };

    const handleContinue = () => {
        const apiKey = secureStorage.getItem('vela_api_key') || '';
        const at = secureStorage.getItem('vela_access_token') || '';
        const rt = secureStorage.getItem('vela_refresh_token') || '';
        const user = JSON.parse(localStorage.getItem('vela_user') || '{}');
        onLoginSuccess?.(apiKey, at, rt, user);
    };

    // DNS record display step
    if (domainStep === 'dns' && dnsRecord) {
        return (
            <div className="space-y-6 animate-in fade-in duration-500">
                <button type="button" onClick={() => setDomainStep('form')} className="flex items-center gap-1 text-xs text-slate-400 hover:text-blue-600 transition-colors font-bold uppercase tracking-widest">
                    <ChevronLeft size={14} /> Back
                </button>
                <div className="text-center space-y-2">
                    <div className="inline-flex items-center justify-center w-14 h-14 bg-amber-50 rounded-full mb-2">
                        <Terminal size={28} className="text-amber-600" />
                    </div>
                    <h3 className="text-xl font-black text-slate-900">Add DNS Record</h3>
                    <p className="text-sm text-slate-500">Publish this TXT record on your domain to verify ownership.</p>
                </div>
                <div className="bg-slate-900 rounded-2xl p-4 space-y-3 font-mono text-xs">
                    <div>
                        <p className="text-slate-500 mb-1">Name</p>
                        <p className="text-emerald-400 break-all">{dnsRecord.name}</p>
                    </div>
                    <div>
                        <p className="text-slate-500 mb-1">Value</p>
                        <p className="text-blue-300 break-all">{dnsRecord.value}</p>
                    </div>
                </div>
                <p className="text-[11px] text-slate-400 text-center">DNS changes can take up to 48 hours to propagate. Once published, click Verify.</p>
                <div className="space-y-3">
                    <button onClick={handleVerifyDomain} disabled={verifyLoading}
                        className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all disabled:opacity-50 flex items-center justify-center gap-2">
                        {verifyLoading ? <><Loader2 className="size-5 animate-spin" /> Checking…</> : 'Verify Domain'}
                    </button>
                    <button onClick={handleContinue} className="w-full py-3 text-sm text-slate-400 hover:text-slate-700 transition-colors font-bold">
                        Skip for now → Enter app
                    </button>
                </div>
            </div>
        );
    }

    // Success step
    if (domainStep === 'verify' && dnsVerified) {
        return (
            <div className="space-y-6 animate-in fade-in zoom-in-95 duration-500 text-center">
                <div className="inline-flex items-center justify-center w-20 h-20 bg-emerald-50 text-emerald-500 rounded-full shadow-inner">
                    <Sparkles size={40} className="animate-bounce" />
                </div>
                <div>
                    <h3 className="text-2xl font-black text-slate-900">Organisation Created!</h3>
                    <p className="text-slate-500 mt-1">Domain verified. Your workspace is ready.</p>
                </div>
                <button onClick={handleContinue}
                    className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all flex items-center justify-center gap-3">
                    GET STARTED <ArrowRight size={20} />
                </button>
            </div>
        );
    }

    return (
        <form onSubmit={(e) => { e.preventDefault(); handleRegister(); }} className="space-y-5">
            <button type="button" onClick={onBack} className="flex items-center gap-1 text-xs text-slate-400 hover:text-blue-600 transition-colors font-bold uppercase tracking-widest mb-2">
                <ChevronLeft size={14} /> Back
            </button>

            <div className="p-3 bg-indigo-50/60 rounded-2xl border border-indigo-100/50 flex gap-3 items-center">
                <Building2 size={16} className="text-indigo-500 shrink-0" />
                <p className="text-[11px] text-indigo-700 font-semibold leading-tight">
                    Organisation workspace · you become the admin. Invite employees after setup.
                </p>
            </div>

            <div className="space-y-4">
                <InputField id="org-company" icon={Building2} label="Company Name" value={orgName}
                    onChange={(e: any) => setOrgName(e.target.value)} placeholder="Nexus Forge Inc." />
                <InputField id="org-email" icon={Mail} label="Work Email" type="email" value={regEmail}
                    onChange={(e: any) => setRegEmail(e.target.value)} placeholder="name@company.com" />
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <InputField id="org-name" icon={User} label="Your Name" value={regDisplayName}
                        onChange={(e: any) => setRegDisplayName(e.target.value)} placeholder="Alex" />
                    <InputField id="org-password" icon={Lock} label="Password" type="password" value={regPassword}
                        onChange={(e: any) => setRegPassword(e.target.value)} placeholder="••••••••" />
                </div>
                {/* Optional domain for verification */}
                <div className="space-y-1.5 group">
                    <label className="text-[11px] font-bold text-slate-400 uppercase tracking-widest ml-1">
                        Company Domain <span className="normal-case font-normal text-slate-300">(optional — for DNS verification)</span>
                    </label>
                    <div className="relative">
                        <div className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-400">
                            <Globe size={18} />
                        </div>
                        <input
                            value={domain}
                            onChange={(e) => setDomain(e.target.value)}
                            placeholder="acme.com"
                            className="w-full pl-11 pr-4 py-3 bg-white/50 backdrop-blur-sm border border-slate-200/60 rounded-xl focus:border-blue-500/50 focus:bg-white focus:ring-4 focus:ring-blue-500/5 outline-none text-slate-800 placeholder:text-slate-300 shadow-sm"
                        />
                    </div>
                </div>
            </div>

            <button type="submit" disabled={isLoading || !orgName.trim() || !regEmail.trim() || !regPassword.trim()}
                className="w-full py-4 bg-slate-900 hover:bg-black text-white rounded-2xl font-black text-lg shadow-xl shadow-slate-900/10 transition-all disabled:opacity-50 active:scale-[0.98]">
                {isLoading ? 'CREATING…' : 'CREATE ORGANISATION'}
            </button>
        </form>
    );
}

// ── Registration type picker ──────────────────────────────────────────────────

function RegisterForm({ setNewApiKey, setStep, setError, isLoading, setIsLoading, onLoginSuccess, onSwitchToLogin }: RegisterFormProps & { onLoginSuccess?: any; onSwitchToLogin?: () => void }) {
    const [regType, setRegType] = useState<'individual' | 'org' | null>(null);

    if (regType === 'individual') {
        return (
            <IndividualRegisterForm
                setError={setError}
                isLoading={isLoading}
                setIsLoading={setIsLoading}
                onLoginSuccess={onLoginSuccess}
                onBack={() => setRegType(null)}
                onSwitchToLogin={onSwitchToLogin}
            />
        );
    }

    if (regType === 'org') {
        return (
            <OrgRegisterForm
                setNewApiKey={setNewApiKey}
                setStep={setStep}
                setError={setError}
                isLoading={isLoading}
                setIsLoading={setIsLoading}
                onLoginSuccess={onLoginSuccess}
                onBack={() => setRegType(null)}
            />
        );
    }

    // Type picker
    return (
        <div className="space-y-5 animate-in fade-in duration-400">
            <div className="text-center space-y-1 mb-2">
                <p className="text-sm font-bold text-slate-600">How will you use Vela?</p>
                <p className="text-xs text-slate-400">You can always create or join an organisation later.</p>
            </div>

            <button
                onClick={() => { setError(null); setRegType('individual'); }}
                className="w-full flex items-center gap-4 p-5 bg-white border-2 border-slate-200 hover:border-blue-500 hover:bg-blue-50/30 rounded-2xl transition-all group text-left"
            >
                <div className="size-12 bg-blue-50 group-hover:bg-blue-100 rounded-2xl flex items-center justify-center shrink-0 transition-colors">
                    <User size={22} className="text-blue-600" />
                </div>
                <div className="flex-1">
                    <p className="font-black text-slate-900 text-base leading-tight">Individual</p>
                    <p className="text-xs text-slate-500 mt-0.5 font-medium">Personal workspace for solo use. Free to start.</p>
                </div>
                <ChevronLeft size={18} className="text-slate-300 group-hover:text-blue-500 rotate-180 transition-colors shrink-0" />
            </button>

            <button
                onClick={() => { setError(null); setRegType('org'); }}
                className="w-full flex items-center gap-4 p-5 bg-white border-2 border-slate-200 hover:border-indigo-500 hover:bg-indigo-50/30 rounded-2xl transition-all group text-left"
            >
                <div className="size-12 bg-indigo-50 group-hover:bg-indigo-100 rounded-2xl flex items-center justify-center shrink-0 transition-colors">
                    <Building2 size={22} className="text-indigo-600" />
                </div>
                <div className="flex-1">
                    <p className="font-black text-slate-900 text-base leading-tight">Organisation</p>
                    <p className="text-xs text-slate-500 mt-0.5 font-medium">Shared workspace for teams with admin controls.</p>
                </div>
                <ChevronLeft size={18} className="text-slate-300 group-hover:text-indigo-500 rotate-180 transition-colors shrink-0" />
            </button>
        </div>
    );
}

function InviteAcceptForm({ inviteToken, setInviteToken, setActiveTab, setError, setSuccess, isLoading, setIsLoading }: InviteAcceptFormProps) {
    const [invitePassword, setInvitePassword] = useState('');
    const [inviteDisplayName, setInviteDisplayName] = useState('');

    const handleAcceptInvite = async () => {
        if (!inviteToken.trim() || !invitePassword.trim()) {
            setError('Invite Token and Password are required.');
            return;
        }

        setIsLoading(true);
        setError(null);

        try {
            await api.post<any>('/auth/accept-invite', {
                token: inviteToken,
                password: invitePassword,
                display_name: inviteDisplayName
            });

            setSuccess("Invitation accepted! Please login.");
            setActiveTab('login');
        } catch (err: any) {
            setError(err.message || 'Failed to accept invitation');
        } finally {
            setIsLoading(false);
        }
    };

    const handleSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        handleAcceptInvite();
    };

    return (
        <form onSubmit={handleSubmit} className="space-y-6">
            <div className="space-y-4">
                <div className="space-y-1.5 group">
                    <label htmlFor="invite-token" className="text-[11px] font-bold text-slate-400 uppercase tracking-widest ml-1">Invite Token</label>
                    <input
                        id="invite-token"
                        type="text"
                        value={inviteToken}
                        onChange={(e) => setInviteToken(e.target.value)}
                        placeholder="Token from email"
                        className="w-full px-4 py-3 bg-white/50 border border-slate-200 rounded-xl font-mono text-xs focus:border-blue-500/50 outline-none"
                    />
                </div>

                <InputField
                    id="invite-name"
                    icon={User}
                    label="Display Name"
                    value={inviteDisplayName}
                    onChange={(e: any) => setInviteDisplayName(e.target.value)}
                    placeholder="John Doe"
                />

                <InputField
                    id="invite-password"
                    icon={Lock}
                    label="Set Password"
                    type="password"
                    value={invitePassword}
                    onChange={(e: any) => setInvitePassword(e.target.value)}
                    placeholder="••••••••"
                />
            </div>

            <button
                type="submit"
                disabled={isLoading || !inviteToken.trim() || !invitePassword.trim()}
                className="w-full py-4.5 bg-slate-900 hover:bg-black text-white rounded-2xl font-black text-lg transition-all disabled:opacity-50 active:scale-[0.98]"
            >
                {isLoading ? 'PROCESSING...' : 'ACCEPT INVITATION'}
            </button>
        </form>
    );
}

function ForgotPasswordForm({ setActiveTab, setError, setSuccess, isLoading, setIsLoading }: any) {
    const [email, setEmail] = useState('');

    const handleForgot = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!email.trim()) {
            setError('Email is required.');
            return;
        }

        setIsLoading(true);
        setError(null);
        setSuccess(null);

        try {
            const r = await api.post<any>('/auth/forgot-password', { email });
            if (r?.email_configured === false) {
                setError(r.message || "Reset emails aren't set up on this server yet.");
            } else {
                setSuccess("If an account exists, a reset link has been sent to your email.");
            }
            setEmail('');
        } catch (err: any) {
            setError(err.message || 'Request failed');
        } finally {
            setIsLoading(false);
        }
    };

    return (
        <form onSubmit={handleForgot} className="space-y-8">
            <div className="space-y-5">
                <InputField
                    id="forgot-email"
                    icon={Mail}
                    label="Work Email"
                    type="email"
                    value={email}
                    onChange={(e: any) => setEmail(e.target.value)}
                    placeholder="name@company.com"
                />
            </div>

            <button
                type="submit"
                disabled={isLoading || !email.trim()}
                className="w-full py-4.5 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all disabled:opacity-50 active:scale-[0.98]"
            >
                {isLoading ? 'SENDING...' : 'SEND RESET LINK'}
            </button>

            <div className="text-center">
                <button
                    type="button"
                    onClick={() => setActiveTab('login')}
                    className="text-xs font-bold text-slate-400 hover:text-blue-600 transition-colors uppercase tracking-widest"
                >
                    Back to Login
                </button>
            </div>
        </form>
    );
}

function PasswordStrengthBar({ password }: { password: string }) {
    const hasLength  = password.length >= 8;
    const hasSpecial = /[\d\W]/.test(password);
    const strength   = [hasLength, hasSpecial].filter(Boolean).length; // 0-2
    const bars       = [0, 1];
    const color      = strength === 0 ? 'bg-slate-200' : strength === 1 ? 'bg-amber-400' : 'bg-emerald-500';
    if (!password) return null;
    return (
        <div className="mt-1.5 space-y-1">
            <div className="flex gap-1.5">
                {bars.map(i => (
                    <div key={i} className={`h-1 flex-1 rounded-full transition-colors duration-300 ${i < strength ? color : 'bg-slate-200'}`} />
                ))}
            </div>
            <ul className="text-[11px] space-y-0.5">
                <li className={hasLength  ? 'text-emerald-600' : 'text-slate-400'}>
                    {hasLength  ? '✓' : '·'} At least 8 characters
                </li>
                <li className={hasSpecial ? 'text-emerald-600' : 'text-slate-400'}>
                    {hasSpecial ? '✓' : '·'} At least one digit or special character
                </li>
            </ul>
        </div>
    );
}

function ResetPasswordForm({ token, setActiveTab, setError, setSuccess, isLoading, setIsLoading }: any) {
    const [password, setPassword] = useState('');
    const [confirmPassword, setConfirmPassword] = useState('');

    const hasLength  = password.length >= 8;
    const hasSpecial = /[\d\W]/.test(password);
    const meetsRules = hasLength && hasSpecial;

    const handleReset = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!password.trim()) {
            setError('Password is required.');
            return;
        }
        if (!meetsRules) {
            setError('Password must be at least 8 characters and contain a digit or special character.');
            return;
        }
        if (password !== confirmPassword) {
            setError('Passwords do not match.');
            return;
        }
        if (!token) {
            setError('Reset link is invalid or missing. Please request a new one.');
            return;
        }

        setIsLoading(true);
        setError(null);

        try {
            await api.post<any>('/auth/reset-password', { token, password });
            setSuccess("Password reset successfully! Please log in with your new password.");
            setActiveTab('login');
        } catch (err: any) {
            setError(err.message || 'Reset failed. The link may have expired — please request a new one.');
        } finally {
            setIsLoading(false);
        }
    };

    return (
        <form onSubmit={handleReset} className="space-y-6">
            <div className="space-y-4">
                <div>
                    <InputField
                        id="reset-password"
                        icon={Lock}
                        label="New Password"
                        type="password"
                        value={password}
                        onChange={(e: any) => setPassword(e.target.value)}
                        placeholder="••••••••"
                    />
                    <PasswordStrengthBar password={password} />
                </div>
                <InputField
                    id="confirm-password"
                    icon={Lock}
                    label="Confirm New Password"
                    type="password"
                    value={confirmPassword}
                    onChange={(e: any) => setConfirmPassword(e.target.value)}
                    placeholder="••••••••"
                />
            </div>

            <button
                type="submit"
                disabled={isLoading || !meetsRules || password !== confirmPassword}
                className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-2xl font-black text-lg shadow-2xl shadow-blue-500/20 transition-all disabled:opacity-50 active:scale-[0.98]"
            >
                {isLoading ? 'RESETTING...' : 'SET NEW PASSWORD'}
            </button>

            <div className="text-center">
                <button
                    type="button"
                    onClick={() => setActiveTab('forgot')}
                    className="text-xs font-bold text-slate-400 hover:text-blue-600 transition-colors uppercase tracking-widest"
                >
                    Request a new link
                </button>
            </div>
        </form>
    );
}

// --- Main Page Component ---

interface AuthPageProps {
    onLoginSuccess: (apiKey: string, accessToken: string, refreshToken: string, user: any) => void;
    isSettingsMode?: boolean;
    user?: { permissions?: string[]; role?: string; email?: string };
    existingKey?: string | null;
}
export function AuthPage({ onLoginSuccess, isSettingsMode = false, user, existingKey: _existingKey }: AuthPageProps) {
    const hasManageUsers = (Array.isArray(user?.permissions) && user.permissions.includes('MANAGE_USERS')) || 
                           (user?.role === 'owner' || user?.role === 'admin');
    const [activeTab, setActiveTab] = useState<AuthTab>(
        isSettingsMode ? 'invite' : 'register'
    );
    const [step, setStep] = useState(1); // For registration wizard

    const [isLoading, setIsLoading] = useState(false);
    const [newApiKey, setNewApiKey] = useState('');
    const [sendInviteMessage, setSendInviteMessage] = useState<string | null>(null);
    const [inviteEmail, setInviteEmail] = useState('');
    const [inviteRole, setInviteRole] = useState('analyst');
    const [generatedInviteLink, setGeneratedInviteLink] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [success, setSuccess] = useState<string | null>(null);
    const [inviteStatuses, setInviteStatuses] = useState<any[]>([]);
    const [actionLoading, setActionLoading] = useState<string | null>(null);

    const [resendEmail, setResendEmail] = useState('');
    const [inviteToken, setInviteToken] = useState('');
    const [resetToken, setResetToken] = useState('');

    useEffect(() => {
        const params = new URLSearchParams(window.location.search);
        const legacy = window.location.pathname.startsWith('/accept-invite') ? params.get('token') : null;
        const token = params.get('invite_token') || legacy;
        if (token) {
            setInviteToken(token);
            setActiveTab('invite');
        }

        const rToken = params.get('reset_token');
        if (rToken) {
            setResetToken(rToken);
            setActiveTab('reset');
        }

        const vToken = params.get('verify_token');
        if (vToken) {
            setActiveTab('login');
            api.post<any>('/auth/verify-email', { token: vToken })
                .then((r) => { setError(null); setSuccess(r?.message || 'Your email address is confirmed. You can sign in now.'); })
                .catch((e: any) => setError(e?.message || 'This confirmation link is invalid or has expired.'))
                .finally(() => {
                    try { window.history.replaceState({}, '', window.location.pathname); } catch { /* ignore */ }
                });
        }
    }, []);

    useEffect(() => {
        if (isSettingsMode) {
            fetchInviteStatuses();
        }
    }, [isSettingsMode]);

    const fetchInviteStatuses = async () => {
        console.log('[AuthPage] Fetching invite statuses...');
        try {
            const res = await api.get<any[]>('/auth/invite/status');
            console.log('[AuthPage] Statuses fetched:', res.length);
            setInviteStatuses(res);
        } catch (err) {
            console.error('[AuthPage] Failed to fetch invite statuses', err);
        }
    };

    const handleRemoveUser = async (email: string, isPending: boolean) => {
        if (!window.confirm(`Are you sure you want to ${isPending ? 'revoke this invite' : 'remove this user'}?`)) {
            return;
        }
        setActionLoading(email);
        try {
            const endpoint = isPending ? `/auth/invite/${email}` : `/auth/users/${email}`;
            await api.delete(endpoint);
            setSuccess(isPending ? 'Invite revoked successfully' : 'User removed successfully');
            fetchInviteStatuses();
        } catch (err: any) {
            setError(err.message || 'Failed to remove user');
        } finally {
            setActionLoading(null);
            setTimeout(() => setSuccess(null), 3000);
        }
    };

    const handleChangeRole = async (email: string, currentRole: string, newRole: string) => {
        if (currentRole === newRole) return;
        if (newRole === 'owner') {
            if (!window.confirm('WARNING: Making this user the Owner will demote you to Admin. You will lose owner privileges. Are you sure you want to hand over ownership?')) {
                return;
            }
        } else {
             if (!window.confirm(`Are you sure you want to change this user's role to ${newRole.replace('_', ' ')}?`)) {
                return;
             }
        }
        setActionLoading(email);
        try {
            await api.put(`/auth/users/${email}/role`, { role: newRole });
            setSuccess('Role updated successfully');
            
            if (newRole === 'owner') {
                // We demoted ourselves! Update local storage user context and refresh page
                const currentUser = JSON.parse(localStorage.getItem('vela_user') || '{}');
                currentUser.role = 'admin';
                localStorage.setItem('vela_user', JSON.stringify(currentUser)); // non-sensitive profile data
                window.location.reload();
            } else {
                fetchInviteStatuses();
            }
        } catch (err: any) {
            setError(err.message || 'Failed to change role');
        } finally {
            setActionLoading(null);
            setTimeout(() => setSuccess(null), 3000);
        }
    };

    const handleSendInvite = async () => {
        if (!inviteEmail.trim()) {
            setError('Email is required.');
            return;
        }

        console.log('[AuthPage] Generating invite for:', inviteEmail);
        setIsLoading(true);
        setError(null);
        setSendInviteMessage(null);
        setGeneratedInviteLink(null);

        try {
            const res = await api.post<any>('/auth/invite', {
                email: inviteEmail,
                role: inviteRole
            });

            const link = res.invite_link || `${window.location.origin}/?invite_token=${res.token}`;
            setGeneratedInviteLink(link);
            setSendInviteMessage(res.email_sent === false
                ? `We couldn't email ${inviteEmail}. Copy the link below and send it to them yourself.`
                : `Invitation emailed to ${inviteEmail}`);
            setInviteEmail('');
            fetchInviteStatuses();
        } catch (err: any) {
            setError(err.message || 'Failed to generate invitation');
        } finally {
            setIsLoading(false);
        }
    };

    const handleContinue = () => {
        const accessToken = secureStorage.getItem('vela_access_token');
        const refreshToken = secureStorage.getItem('vela_refresh_token');
        const user = JSON.parse(localStorage.getItem('vela_user') || '{}');
        if (newApiKey && accessToken && refreshToken) {
            onLoginSuccess(newApiKey, accessToken, refreshToken, user);
        }
    };

    if (isSettingsMode) {
        if (!hasManageUsers) {
            return (
                <div className="space-y-8 animate-in fade-in duration-700">
                    <div className="flex items-center gap-4">
                        <div className="p-4 bg-gradient-to-br from-red-500 to-rose-600 text-white rounded-2xl shadow-lg shadow-red-500/20">
                            <Lock size={24} />
                        </div>
                        <div>
                            <h2 className="text-2xl font-black text-slate-900 tracking-tight">Access Denied</h2>
                            <p className="text-slate-500 text-sm font-medium">You do not have permission to manage users.</p>
                        </div>
                    </div>
                </div>
            );
        }
        return (
            <div className="max-w-4xl mx-auto py-12 px-6 md:px-12 space-y-10 animate-in fade-in slide-in-from-bottom-4 duration-700">
                <div className="flex items-center gap-4">
                    <div className="p-4 bg-gradient-to-br from-blue-500 to-indigo-600 text-white rounded-2xl shadow-lg shadow-blue-500/20">
                        <UserPlus size={24} />
                    </div>
                    <div>
                        <h2 className="text-2xl font-black text-slate-900 tracking-tight">Invite Team Members</h2>
                        <p className="text-slate-500 text-sm font-medium">Collaborate by inviting your colleagues.</p>
                    </div>
                </div>

                <div className="bg-white/70 backdrop-blur-md rounded-[1.5rem] md:rounded-[2rem] p-5 md:p-8 border border-slate-200/50 shadow-xl shadow-slate-200/20 space-y-6">
                    {error && (
                        <div className="flex items-start gap-3 text-red-600 bg-red-50/80 backdrop-blur-sm p-4 rounded-2xl text-[13px] border border-red-100 animate-in fade-in slide-in-from-top-4 duration-500">
                            <AlertCircle className="size-5 shrink-0" />
                            <span className="font-semibold leading-relaxed">{error}</span>
                        </div>
                    )}
                    {success && (
              <div className="bg-emerald-50 border border-emerald-100 text-emerald-700 px-4 py-3 rounded-2xl flex items-center gap-3 animate-in fade-in slide-in-from-top-4 duration-300">
                <CheckCircle size={20} className="shrink-0" />
                <p className="text-sm font-medium">{success}</p>
              </div>
            )}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 md:gap-6">
                        <InputField
                            icon={Mail}
                            label="Email Address"
                            type="email"
                            value={inviteEmail}
                            onChange={(e: any) => setInviteEmail(e.target.value)}
                            placeholder="name@company.com"
                        />

                        <div className="space-y-1.5 group">
                            <label className="text-[11px] font-bold text-slate-400 uppercase tracking-widest ml-1">Assigned Role</label>
                            <select
                                value={inviteRole}
                                onChange={(e) => setInviteRole(e.target.value)}
                                className="w-full px-4 py-3 bg-white/50 backdrop-blur-sm border border-slate-200/60 rounded-xl focus:border-blue-500/50 focus:bg-white focus:ring-4 focus:ring-blue-500/5 transition-all outline-none appearance-none cursor-pointer text-slate-800 shadow-sm"
                            >
                                <option value="analyst">Analyst</option>
                                <option value="admin">Admin</option>
                                <option value="business_owner">Business Owner</option>
                                <option value="product_manager">Product Manager</option>
                                <option value="operation_manager">Operations Manager</option>
                                <option value="viewer">Viewer</option>
                            </select>
                        </div>
                    </div>

                    <button
                        onClick={handleSendInvite}
                        disabled={isLoading || !inviteEmail.trim()}
                        className="w-full py-4 bg-slate-900 hover:bg-black text-white rounded-2xl font-bold shadow-xl shadow-slate-900/10 transition-all disabled:opacity-50 flex items-center justify-center gap-2 active:scale-[0.98]"
                    >
                        {isLoading ? <div className="animate-spin rounded-full h-5 w-5 border-t-2 border-white" /> : <Zap size={18} />}
                        Send Invitation Link
                    </button>

                    {sendInviteMessage && (
                        <div className="p-4 bg-emerald-50 text-emerald-700 rounded-xl flex items-center justify-between shadow-inner border border-emerald-100/50">
                            <div className="flex items-center gap-3">
                                <CheckCircle className="size-5 text-emerald-500" />
                                <span className="font-semibold">{sendInviteMessage}</span>
                            </div>
                        </div>
                    )}

                    {generatedInviteLink && (
                        <div className="p-4 bg-slate-50 border border-slate-200 rounded-xl space-y-3 shadow-inner">
                            <label className="text-xs font-bold text-slate-500 uppercase tracking-widest flex items-center gap-2">
                                <LinkIcon size={14} />
                                Shareable Invite Link
                            </label>
                            <div className="flex gap-2">
                                <input
                                    readOnly
                                    value={generatedInviteLink}
                                    className="flex-1 bg-white border border-slate-200 rounded-lg px-3 py-2 text-sm text-slate-600 font-mono outline-none shadow-sm"
                                    onClick={(e) => (e.target as HTMLInputElement).select()}
                                />
                                <button
                                    onClick={async () => {
                                        try {
                                            await navigator.clipboard.writeText(generatedInviteLink);
                                            const btn = document.getElementById('copy-btn');
                                            if (btn) {
                                                const original = btn.innerText;
                                                btn.innerText = 'Copied!';
                                                setTimeout(() => btn.innerText = original, 2000);
                                            }
                                        } catch (e) {
                                            console.warn('Clipboard failed:', e);
                                        }
                                    }}
                                    id="copy-btn"
                                    className="px-4 bg-slate-200 hover:bg-slate-300 text-slate-700 font-semibold rounded-lg text-sm transition-colors cursor-pointer"
                                >
                                    Copy
                                </button>
                            </div>
                        </div>
                    )}

                    {inviteStatuses.length > 0 && (
                        <div className="pt-4 space-y-4">
                            <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                                <h3 className="text-xs font-black text-slate-400 uppercase tracking-widest">Invitation Status</h3>
                                <span className="text-[10px] bg-slate-100 text-slate-500 px-2 py-0.5 rounded-full font-bold">
                                    {inviteStatuses.length} TOTAL
                                </span>
                            </div>
                            <div className="space-y-3 max-h-[300px] overflow-y-auto pr-2 custom-scrollbar">
                                {inviteStatuses.map((status, idx) => (
                                    <div key={idx} className="flex items-center justify-between p-3 bg-slate-50/50 rounded-xl border border-slate-100/50 group hover:bg-white hover:shadow-sm transition-all">
                                        <div className="flex items-center gap-3">
                                            <div className={`p-2 rounded-lg ${
                                                status.status === 'accepted' ? 'bg-emerald-50 text-emerald-500' :
                                                status.status === 'expired' ? 'bg-rose-50 text-rose-500' :
                                                'bg-amber-50 text-amber-500'
                                            }`}>
                                                {status.status === 'accepted' ? <CheckCircle size={16} /> : 
                                                 status.status === 'expired' ? <AlertCircle size={16} /> :
                                                 <Mail size={16} />}
                                            </div>
                                            <div>
                                                <p className="text-sm font-bold text-slate-700 leading-none mb-1">{status.email}</p>
                                                <p className="text-[10px] text-slate-400 font-medium uppercase tracking-wider">
                                                {(status.role || 'analyst').replace('_', ' ')} • {status.status === 'accepted' ? (status.display_name || status.email.split('@')[0]) : status.status}
                                                </p>
                                            </div>
                                        </div>
                                        <div className="flex items-center gap-4">
                                            {/* Role Select */}
                                            {hasManageUsers && status.email !== user?.email && status.status === 'accepted' && (
                                                <select 
                                                    value={status.role || 'viewer'}
                                                    onChange={(e) => handleChangeRole(status.email, status.role, e.target.value)}
                                                    disabled={actionLoading === status.email || (user?.role !== 'owner' && status.role === 'owner')}
                                                    className="text-xs bg-white border border-slate-200 rounded px-2 py-1 outline-none font-medium text-slate-600 focus:border-blue-400 disabled:opacity-50 cursor-pointer"
                                                >
                                                    <option value="viewer">Viewer</option>
                                                    <option value="analyst">Analyst</option>
                                                    <option value="operation_manager">Operations Manager</option>
                                                    <option value="product_manager">Product Manager</option>
                                                    <option value="business_owner">Business Owner</option>
                                                    <option value="marketing_team">Marketing Team</option>
                                                    <option value="sales_team">Sales Team</option>
                                                    <option value="admin">Admin</option>
                                                    {user?.role === 'owner' && <option value="owner">Owner</option>}
                                                </select>
                                            )}

                                            {status.last_login && (
                                                <div className="text-right hidden sm:block">
                                                    <p className="text-[9px] text-slate-400 font-bold uppercase tracking-tighter">Last Login</p>
                                                    <p className="text-[10px] text-slate-500 font-semibold italic">
                                                        {new Date(status.last_login).toLocaleDateString()}
                                                    </p>
                                                </div>
                                            )}

                                            {/* Remove Button */}
                                            {hasManageUsers && status.email !== user?.email && (user?.role === 'owner' || status.role !== 'owner') && (
                                                <button
                                                    onClick={() => handleRemoveUser(status.email, status.status !== 'accepted')}
                                                    disabled={actionLoading === status.email}
                                                    className="p-1.5 text-slate-400 hover:text-red-500 hover:bg-red-50 rounded-lg transition-colors disabled:opacity-50"
                                                    title={status.status === 'accepted' ? "Remove User" : "Revoke Invite"}
                                                >
                                                    <Trash2 size={16} />
                                                </button>
                                            )}
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </div>
            </div>
        );
    }

    return (
        <div className="flex items-center justify-center min-h-screen bg-[#F8FAFC] overflow-hidden relative">
            {/* Animated Background Orbs */}
            <div className="absolute top-[-10%] left-[-10%] w-[40%] h-[40%] bg-blue-400/10 rounded-full blur-[120px] animate-pulse" />
            <div className="absolute bottom-[-10%] right-[-10%] w-[40%] h-[40%] bg-indigo-400/10 rounded-full blur-[120px] animate-pulse" style={{ animationDelay: '1s' }} />

            <div className="w-full max-w-[480px] p-6 relative z-10">
                {/* Branding Section */}
                <div className="text-center mb-10 space-y-4">
                    <div className="inline-flex items-center justify-center p-4 bg-white rounded-3xl shadow-2xl shadow-blue-500/10 ring-1 ring-slate-100 mb-2 group transition-all hover:rotate-12">
                        <TrendingUp size={36} className="text-blue-600" />
                    </div>
                    <div className="space-y-1">
                        <h1 className="text-4xl font-black text-slate-900 tracking-tighter">
                            <span className="bg-gradient-to-r from-blue-600 to-indigo-600 bg-clip-text text-transparent">VELA</span>
                        </h1>
                        <div className="flex items-center justify-center gap-2 text-slate-400 text-sm font-bold uppercase tracking-[0.2em]">
                            <ShieldCheck size={14} />
                            Enterprise Analytics
                        </div>
                    </div>
                </div>

                <div className="bg-white/80 backdrop-blur-xl rounded-[2.5rem] shadow-2xl shadow-blue-500/5 border border-white p-2">
                    {/* Glass Tabs */}
                    {!newApiKey && (
                        <div className="flex flex-wrap sm:flex-nowrap gap-1 p-1.5 bg-slate-100/50 rounded-2xl md:rounded-[2rem] mb-2">
                            {(['register', 'login', 'invite'] as const).map((tab) => (
                                <button
                                    key={tab}
                                    onClick={() => { setActiveTab(tab); setError(null); }}
                                    className={`flex-1 flex items-center justify-center gap-2 py-2.5 md:py-3 px-2 rounded-xl md:rounded-[1.5rem] text-xs md:text-sm font-bold transition-all duration-300 ${activeTab === tab
                                            ? 'bg-white shadow-lg text-blue-600'
                                            : 'text-slate-400 hover:text-slate-600'
                                        }`}
                                >
                                    {tab === 'register' && <UserPlus size={16} />}
                                    {tab === 'login' && <LogIn size={16} />}
                                    {tab === 'invite' && <Mail size={16} />}
                                    {tab.charAt(0).toUpperCase() + tab.slice(1)}
                                </button>
                            ))}
                        </div>
                    )}

                    <div className="p-8 pt-6">
                        {error && (
                            <div className="flex items-start gap-3 text-red-600 bg-red-50/80 backdrop-blur-sm p-4 rounded-2xl text-[13px] mb-8 border border-red-100 animate-in fade-in slide-in-from-top-4 duration-500">
                                <AlertCircle className="size-5 shrink-0" />
                                <span className="font-semibold leading-relaxed">
                                    {error}
                                    {/confirm your email/i.test(error) && (
                                        <span className="mt-2 flex gap-2 items-center">
                                            <input
                                                value={resendEmail}
                                                onChange={(e) => setResendEmail(e.target.value)}
                                                placeholder="Your email"
                                                className="px-2 py-1 rounded border border-red-200 text-slate-700 text-xs"
                                            />
                                            <button
                                                type="button"
                                                className="underline text-xs"
                                                onClick={async () => {
                                                    try {
                                                        const r = await api.post<any>('/auth/resend-verification', { email: resendEmail });
                                                        setError(null);
                                                        setSuccess(r?.message || 'Sent.');
                                                    } catch (e: any) { setError(e?.message || 'Could not send.'); }
                                                }}
                                            >Send a new link</button>
                                        </span>
                                    )}
                                </span>
                            </div>
                        )}

                        {newApiKey && step === 2 ? (
                            <div className="space-y-8 animate-in fade-in zoom-in-95 duration-700">
                                <div className="text-center space-y-4">
                                    <div className="inline-flex items-center justify-center w-20 h-20 bg-emerald-50 text-emerald-500 rounded-full shadow-inner mb-2">
                                        <Sparkles size={40} className="animate-bounce" />
                                    </div>
                                    <div>
                                        <h2 className="text-3xl font-black text-slate-900 tracking-tight">Success!</h2>
                                        <p className="text-slate-500 font-medium px-4">Your organization workspace has been provisioned.</p>
                                    </div>
                                </div>

                                <div className="space-y-3 bg-slate-50/50 p-4 md:p-6 rounded-2xl md:rounded-3xl border border-slate-100">
                                    <label className="text-[11px] font-bold text-slate-400 uppercase tracking-widest ml-1">Secure API Key</label>
                                    <div className="relative group">
                                        <input
                                            type="text"
                                            value={newApiKey}
                                            readOnly
                                            className="w-full pl-4 pr-12 py-3 md:py-4 bg-white border border-slate-200 rounded-xl md:rounded-2xl font-mono text-[10px] md:text-xs text-slate-600 shadow-sm"
                                        />
                                        <button
                                            onClick={() => {
                                                navigator.clipboard.writeText(newApiKey);
                                                setCopied(true);
                                                setTimeout(() => setCopied(false), 2000);
                                            }}
                                            className="absolute right-2 top-2 p-2 rounded-xl bg-slate-50 text-slate-400 hover:text-blue-600 transition-all"
                                        >
                                            {copied ? <CheckCircle size={20} className="text-emerald-500" /> : <Copy size={20} />}
                                        </button>
                                    </div>
                                    <div className="flex items-start gap-2 text-[10px] text-amber-600 font-bold uppercase tracking-wider bg-amber-50 p-3 rounded-xl border border-amber-100">
                                        <AlertCircle size={14} className="shrink-0" />
                                        Store this safely. It identifies your organization.
                                    </div>
                                </div>

                                <button
                                    onClick={handleContinue}
                                    className="w-full h-16 bg-blue-600 hover:bg-blue-700 text-white rounded-[1.5rem] font-black tracking-wide shadow-2xl shadow-blue-500/20 transition-all flex items-center justify-center gap-3 active:scale-[0.98]"
                                >
                                    GET STARTED
                                    <ArrowRight size={24} />
                                </button>
                            </div>
                        ) : activeTab === 'register' ? (
                            <div key="reg" className="animate-in fade-in slide-in-from-right-8 duration-500">
                                <RegisterForm
                                    setNewApiKey={setNewApiKey}
                                    setStep={setStep}
                                    setError={setError}
                                    isLoading={isLoading}
                                    setIsLoading={setIsLoading}
                                    onLoginSuccess={onLoginSuccess}
                                    onSwitchToLogin={() => { setActiveTab('login'); setError(null); }}
                                />
                            </div>
                        ) : activeTab === 'login' ? (
                            <div key="login" className="animate-in fade-in slide-in-from-left-8 duration-500">
                                <LoginForm
                                    onLoginSuccess={onLoginSuccess}
                                    setError={setError}
                                    setActiveTab={setActiveTab}
                                    isLoading={isLoading}
                                    setIsLoading={setIsLoading}
                                />
                            </div>
                        ) : activeTab === 'forgot' ? (
                            <div key="forgot" className="animate-in fade-in slide-in-from-bottom-8 duration-500">
                                <div className="mb-6 text-center space-y-1">
                                    <h2 className="text-2xl font-black text-slate-900 tracking-tight">Forgot password?</h2>
                                    <p className="text-slate-500 text-sm">Enter your email and we'll send a reset link.</p>
                                </div>
                                <ForgotPasswordForm
                                    setActiveTab={setActiveTab}
                                    setError={setError}
                                    setSuccess={setSuccess}
                                    isLoading={isLoading}
                                    setIsLoading={setIsLoading}
                                />
                            </div>
                        ) : activeTab === 'reset' ? (
                            <div key="reset" className="animate-in fade-in slide-in-from-bottom-8 duration-500">
                                <div className="mb-6 text-center space-y-1">
                                    <h2 className="text-2xl font-black text-slate-900 tracking-tight">Set new password</h2>
                                    <p className="text-slate-500 text-sm">Choose a strong password for your account.</p>
                                </div>
                                <ResetPasswordForm
                                    token={resetToken}
                                    setActiveTab={setActiveTab}
                                    setError={setError}
                                    setSuccess={setSuccess}
                                    isLoading={isLoading}
                                    setIsLoading={setIsLoading}
                                />
                            </div>
                        ) : (
                            <div key="invite" className="animate-in fade-in slide-in-from-bottom-8 duration-500">
                                <InviteAcceptForm
                                    inviteToken={inviteToken}
                                    setInviteToken={setInviteToken}
                                    setActiveTab={setActiveTab}
                                    setError={setError}
                                    setSuccess={setSuccess}
                                    isLoading={isLoading}
                                    setIsLoading={setIsLoading}
                                />
                            </div>
                        )}
                    </div>
                </div>

                <div className="text-center mt-10">
                    <p className="text-[10px] text-slate-400 font-bold uppercase tracking-widest">
                        Vela Platform v2.0.4 • SOC2 Compliant
                    </p>
                </div>
            </div>
        </div>
    );
}
