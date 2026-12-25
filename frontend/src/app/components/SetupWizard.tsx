import { friendlyMessage } from '../../lib/friendlyError';
import { useState } from 'react';
import { Sparkles, ChevronRight, Eye, EyeOff, CheckCircle2, AlertTriangle, Loader2, ExternalLink } from 'lucide-react';

interface ProviderInfo {
  value: string;
  label: string;
  placeholder: string;
  description: string;
  keyUrl: string;
  keyLabel: string;
  models: { value: string; label: string; badge?: string }[];
  defaultModel: string;
  keyOptional?: boolean;      // local servers (Ollama) need no key
  baseUrl?: 'required' | 'optional';
  baseUrlPlaceholder?: string;
}

const LLM_PROVIDERS: ProviderInfo[] = [
  {
    value: 'google',
    label: 'Google Gemini',
    placeholder: 'AIzaSy...',
    description: 'Fast, affordable, and highly capable. Recommended for most users.',
    keyUrl: 'https://aistudio.google.com/apikey',
    keyLabel: 'Get your key at Google AI Studio',
    models: [
      { value: 'gemini-3.8-flash', label: 'Gemini 3.8 Flash', badge: 'Recommended' },
      { value: 'gemini-3.6-flash', label: 'Gemini 3.6 Flash' },
      { value: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite', badge: 'Fastest' },
    ],
    defaultModel: 'gemini-3.8-flash',
  },
  {
    value: 'openai',
    label: 'OpenAI',
    placeholder: 'sk-...',
    description: 'GPT-4o and family. Industry-standard with excellent reasoning.',
    keyUrl: 'https://platform.openai.com/api-keys',
    keyLabel: 'Get your key at OpenAI Platform',
    models: [
      { value: 'gpt-4o', label: 'GPT-4o', badge: 'Recommended' },
      { value: 'gpt-4o-mini', label: 'GPT-4o Mini', badge: 'Fastest' },
      { value: 'gpt-4-turbo', label: 'GPT-4 Turbo' },
      { value: 'gpt-3.5-turbo', label: 'GPT-3.5 Turbo', badge: 'Budget' },
    ],
    defaultModel: 'gpt-4o',
  },
  {
    value: 'anthropic',
    label: 'Anthropic Claude',
    placeholder: 'sk-ant-...',
    description: 'Claude models excel at nuanced analysis and following complex instructions.',
    keyUrl: 'https://console.anthropic.com/keys',
    keyLabel: 'Get your key at Anthropic Console',
    models: [
      { value: 'claude-3-5-sonnet-20241022', label: 'Claude 3.5 Sonnet', badge: 'Recommended' },
      { value: 'claude-3-5-haiku-20241022', label: 'Claude 3.5 Haiku', badge: 'Fastest' },
      { value: 'claude-3-opus-20240229', label: 'Claude 3 Opus', badge: 'Most Capable' },
    ],
    defaultModel: 'claude-3-5-sonnet-20241022',
  },
  {
    value: 'azure_openai',
    label: 'Azure OpenAI',
    placeholder: 'Your Azure key',
    description: 'Enterprise-grade OpenAI models hosted on Microsoft Azure.',
    keyUrl: 'https://portal.azure.com/#blade/Microsoft_Azure_ProjectOxford/CognitiveServicesHub/OpenAI',
    keyLabel: 'Manage keys in Azure Portal',
    models: [
      { value: 'gpt-4o', label: 'GPT-4o', badge: 'Recommended' },
      { value: 'gpt-4-turbo', label: 'GPT-4 Turbo' },
      { value: 'gpt-35-turbo', label: 'GPT-3.5 Turbo', badge: 'Budget' },
    ],
    defaultModel: 'gpt-4o',
  },
  {
    value: 'deepseek',
    label: 'DeepSeek',
    placeholder: 'sk-...',
    description: 'Low-cost, strong reasoning and coding models via the DeepSeek API.',
    keyUrl: 'https://platform.deepseek.com/api_keys',
    keyLabel: 'Get your key at DeepSeek Platform',
    models: [
      { value: 'deepseek-chat', label: 'DeepSeek Chat', badge: 'Recommended' },
    ],
    defaultModel: 'deepseek-chat',
  },
  {
    value: 'qwen',
    label: 'Alibaba Qwen',
    placeholder: 'sk-...',
    description: 'Qwen models through Alibaba Cloud Model Studio (DashScope, international endpoint).',
    keyUrl: 'https://bailian.console.alibabacloud.com/?apiKey=1',
    keyLabel: 'Get your key at Alibaba Cloud Model Studio',
    models: [
      { value: 'qwen-plus', label: 'Qwen Plus', badge: 'Recommended' },
      { value: 'qwen-max', label: 'Qwen Max', badge: 'Most Capable' },
      { value: 'qwen-turbo', label: 'Qwen Turbo', badge: 'Fastest' },
    ],
    defaultModel: 'qwen-plus',
  },
  {
    value: 'mistral',
    label: 'Mistral AI',
    placeholder: 'Your Mistral key',
    description: 'European open-weight and hosted models from Mistral AI.',
    keyUrl: 'https://console.mistral.ai/api-keys',
    keyLabel: 'Get your key at Mistral Console',
    models: [
      { value: 'mistral-large-latest', label: 'Mistral Large', badge: 'Recommended' },
      { value: 'mistral-small-latest', label: 'Mistral Small', badge: 'Fastest' },
    ],
    defaultModel: 'mistral-large-latest',
  },
  {
    value: 'groq',
    label: 'Groq',
    placeholder: 'gsk_...',
    description: 'Very fast hosted open models (Llama and others) on Groq hardware.',
    keyUrl: 'https://console.groq.com/keys',
    keyLabel: 'Get your key at Groq Console',
    models: [
      { value: 'llama-3.3-70b-versatile', label: 'Llama 3.3 70B', badge: 'Recommended' },
      { value: 'llama-3.1-8b-instant', label: 'Llama 3.1 8B', badge: 'Fastest' },
    ],
    defaultModel: 'llama-3.3-70b-versatile',
  },
  {
    value: 'openrouter',
    label: 'OpenRouter',
    placeholder: 'sk-or-...',
    description: 'One key, hundreds of models from many vendors.',
    keyUrl: 'https://openrouter.ai/keys',
    keyLabel: 'Get your key at OpenRouter',
    models: [],
    defaultModel: '',
  },
  {
    value: 'xai',
    label: 'xAI (Grok)',
    placeholder: 'xai-...',
    description: 'Grok models from xAI.',
    keyUrl: 'https://console.x.ai',
    keyLabel: 'Get your key at xAI Console',
    models: [],
    defaultModel: '',
  },
  {
    value: 'together',
    label: 'Together AI',
    placeholder: 'Your Together key',
    description: 'Hosted open-source models.',
    keyUrl: 'https://api.together.ai/settings/api-keys',
    keyLabel: 'Get your key at Together AI',
    models: [],
    defaultModel: '',
  },
  {
    value: 'fireworks',
    label: 'Fireworks AI',
    placeholder: 'fw_...',
    description: 'Fast hosted open-source models.',
    keyUrl: 'https://fireworks.ai/account/api-keys',
    keyLabel: 'Get your key at Fireworks AI',
    models: [],
    defaultModel: '',
  },
  {
    value: 'cerebras',
    label: 'Cerebras',
    placeholder: 'csk-...',
    description: 'Very fast hosted open models.',
    keyUrl: 'https://cloud.cerebras.ai',
    keyLabel: 'Get your key at Cerebras Cloud',
    models: [],
    defaultModel: '',
  },
  {
    value: 'ollama',
    label: 'Ollama (local)',
    placeholder: '(no key needed)',
    description: 'Run models on your own machine. Nothing leaves your computer.',
    keyUrl: 'https://ollama.com/download',
    keyLabel: 'Install Ollama',
    models: [],
    defaultModel: '',
    keyOptional: true,
    baseUrl: 'optional',
    baseUrlPlaceholder: 'http://localhost:11434/v1',
  },
  {
    value: 'openai_compatible',
    label: 'Custom (OpenAI-compatible)',
    placeholder: 'Your key',
    description: 'Any service with an OpenAI-compatible API (vLLM, LM Studio, LiteLLM, a new vendor...).',
    keyUrl: 'https://platform.openai.com/docs/api-reference',
    keyLabel: 'OpenAI API format reference',
    models: [],
    defaultModel: '',
    baseUrl: 'required',
    baseUrlPlaceholder: 'https://your-host/v1',
  },
  {
    value: 'huggingface',
    label: 'HuggingFace',
    placeholder: 'hf_...',
    description: 'Access open-source models via the HuggingFace Inference API.',
    keyUrl: 'https://huggingface.co/settings/tokens',
    keyLabel: 'Get your token at HuggingFace',
    models: [
      { value: 'mistralai/Mistral-7B-Instruct-v0.3', label: 'Mistral 7B Instruct', badge: 'Recommended' },
      { value: 'meta-llama/Meta-Llama-3-8B-Instruct', label: 'Llama 3 8B Instruct' },
      { value: 'microsoft/Phi-3-mini-4k-instruct', label: 'Phi-3 Mini' },
    ],
    defaultModel: 'mistralai/Mistral-7B-Instruct-v0.3',
  },
];

interface SetupWizardProps {
  onComplete: () => void;
}

export function SetupWizard({ onComplete }: SetupWizardProps) {
  const [step, setStep] = useState(0);
  const [provider, setProvider] = useState('google');
  const [modelName, setModelName] = useState('gemini-3.8-flash');
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [azureEndpoint, setAzureEndpoint] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [fetchedModels, setFetchedModels] = useState<string[]>([]);
  const [fetching, setFetching] = useState(false);
  const [fetchNote, setFetchNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const selectedProvider = LLM_PROVIDERS.find(p => p.value === provider)!;

  const handleProviderChange = (val: string) => {
    setProvider(val);
    const info = LLM_PROVIDERS.find(p => p.value === val)!;
    setModelName(info.defaultModel);
    setApiKey('');
    setBaseUrl('');
    setFetchedModels([]);
    setFetchNote('');
    setError('');
  };

  // Ask the provider which models this key can use (nothing is saved).
  const handleFetchModels = async () => {
    setFetching(true);
    setFetchNote('');
    try {
      const BASE = (window as any).__VELA_API_URL__ || 'http://localhost:8000';
      const res = await fetch(`${BASE}/api/desktop/models`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider, api_key: apiKey || undefined,
          base_url: baseUrl || undefined,
          azure_endpoint: provider === 'azure_openai' ? azureEndpoint : undefined,
          llm_base_url: baseUrl || undefined,
        }),
      });
      const data = await res.json();
      if (data.error) {
        setFetchedModels([]);
        setFetchNote(friendlyMessage(data.error));
      } else if (!data.models?.length) {
        setFetchNote('This provider does not list models — type the model name instead.');
      } else {
        setFetchedModels(data.models);
        setFetchNote(`${data.models.length} models available to your key.`);
      }
    } catch (e: any) {
      setFetchNote(e.message || 'Could not reach the backend.');
    } finally {
      setFetching(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setError('');
    try {
      const BASE = (window as any).__VELA_API_URL__ || 'http://localhost:8000';
      const res = await fetch(`${BASE}/api/desktop/configure`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          llm_provider: provider,
          llm_api_key: apiKey,
          llm_model_name: modelName,
          azure_endpoint: provider === 'azure_openai' ? azureEndpoint : undefined,
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(friendlyMessage(data.detail, res.status) || 'We could not save your settings. Please try again.');
      }
      setStep(3);
    } catch (e: any) {
      setError(friendlyMessage(e) || 'We could not reach the app. Make sure Vela is running and try again.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[100] bg-gradient-to-br from-slate-900 via-blue-950 to-slate-900 flex items-center justify-center p-4">
      <div className="w-full max-w-lg bg-white/5 backdrop-blur-xl rounded-2xl border border-white/10 shadow-2xl overflow-hidden">
        {/* Progress bar */}
        <div className="h-1 bg-white/10">
          <div
            className="h-full bg-blue-500 transition-all duration-500 ease-out"
            style={{ width: `${((step + 1) / 4) * 100}%` }}
          />
        </div>

        <div className="p-8">
          {/* ── Step 0: Welcome ── */}
          {step === 0 && (
            <div className="text-center space-y-6">
              <div className="inline-flex items-center justify-center w-16 h-16 rounded-2xl bg-blue-500/20 text-blue-400">
                <Sparkles size={32} />
              </div>
              <div>
                <h1 className="text-2xl font-bold text-white">Welcome to Vela</h1>
                <p className="mt-2 text-slate-400">Your AI-powered analytics platform, running locally on your machine.</p>
              </div>
              <div className="bg-amber-500/10 border border-amber-500/20 rounded-lg px-4 py-3 text-sm text-amber-300">
                <AlertTriangle size={16} className="inline mr-2" />
                This is a <strong>beta preview</strong> for testing purposes. Some features may be unstable.
              </div>
              <button
                onClick={() => setStep(1)}
                className="w-full py-3 px-6 bg-blue-600 hover:bg-blue-500 text-white font-medium rounded-xl transition-colors flex items-center justify-center gap-2"
              >
                Get Started <ChevronRight size={18} />
              </button>
            </div>
          )}

          {/* ── Step 1: Provider Selection ── */}
          {step === 1 && (
            <div className="space-y-5">
              <div>
                <h2 className="text-xl font-bold text-white">Choose Your LLM Provider</h2>
                <p className="mt-1 text-sm text-slate-400">Vela needs an LLM to power its analytics engine.</p>
              </div>
              <div className="space-y-2">
                {LLM_PROVIDERS.map(p => (
                  <button
                    key={p.value}
                    onClick={() => handleProviderChange(p.value)}
                    className={`w-full text-left px-4 py-3 rounded-xl border transition-all ${
                      provider === p.value
                        ? 'border-blue-500 bg-blue-500/10 text-white'
                        : 'border-white/10 bg-white/5 text-slate-300 hover:border-white/20 hover:bg-white/10'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{p.label}</span>
                      {p.value === 'google' && (
                        <span className="text-xs bg-emerald-500/20 text-emerald-400 px-2 py-0.5 rounded-full border border-emerald-500/30">
                          Recommended
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-slate-500">{p.description}</p>
                  </button>
                ))}
              </div>
              <div className="flex gap-3">
                <button onClick={() => setStep(0)} className="flex-1 py-3 px-6 bg-white/5 hover:bg-white/10 text-slate-300 font-medium rounded-xl border border-white/10 transition-colors">
                  Back
                </button>
                <button onClick={() => setStep(2)} className="flex-1 py-3 px-6 bg-blue-600 hover:bg-blue-500 text-white font-medium rounded-xl transition-colors flex items-center justify-center gap-2">
                  Next <ChevronRight size={18} />
                </button>
              </div>
            </div>
          )}

          {/* ── Step 2: API Key + Model ── */}
          {step === 2 && (
            <div className="space-y-5">
              <div>
                <h2 className="text-xl font-bold text-white">Configure {selectedProvider.label}</h2>
                <p className="mt-1 text-sm text-slate-400">Your key is stored locally and never sent anywhere except directly to {selectedProvider.label}.</p>
              </div>

              {/* Model: pick from the list or type any model name */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="block text-xs font-medium text-slate-400">Model</label>
                  <button
                    type="button"
                    onClick={handleFetchModels}
                    disabled={fetching || (!apiKey.trim() && !selectedProvider.keyOptional)}
                    className="text-xs text-blue-400 hover:text-blue-300 disabled:text-slate-600 flex items-center gap-1 transition-colors"
                  >
                    {fetching ? <><Loader2 size={11} className="animate-spin" /> Loading…</> : 'Fetch available models'}
                  </button>
                </div>
                <input
                  type="text"
                  list="vela-model-options"
                  value={modelName}
                  onChange={e => setModelName(e.target.value)}
                  placeholder="e.g. a model name from your provider"
                  className="w-full px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 text-sm font-mono"
                />
                <datalist id="vela-model-options">
                  {(fetchedModels.length
                    ? fetchedModels.map(m => ({ value: m, label: m }))
                    : selectedProvider.models
                  ).map(m => <option key={m.value} value={m.value}>{m.label}</option>)}
                </datalist>
                {fetchNote && <p className="mt-1.5 text-xs text-slate-400">{fetchNote}</p>}
                {fetchedModels.length > 0 && modelName.trim() && !fetchedModels.includes(modelName.trim()) && (
                  <p className="mt-1.5 text-xs text-amber-300">
                    “{modelName}” is not in your key's model list — it may be retired. Pick one from the list.
                  </p>
                )}
              </div>

              {/* Base URL (custom endpoint / Ollama) */}
              {selectedProvider.baseUrl && (
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1.5">
                    Base URL{selectedProvider.baseUrl === 'optional' ? ' (optional)' : ''}
                  </label>
                  <input
                    type="text"
                    value={baseUrl}
                    onChange={e => setBaseUrl(e.target.value)}
                    placeholder={selectedProvider.baseUrlPlaceholder}
                    className="w-full px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 text-sm font-mono"
                  />
                </div>
              )}

              {/* API Key input */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="block text-xs font-medium text-slate-400">API Key</label>
                  <a
                    href={selectedProvider.keyUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs text-blue-400 hover:text-blue-300 flex items-center gap-1 transition-colors"
                  >
                    {selectedProvider.keyLabel} <ExternalLink size={11} />
                  </a>
                </div>
                <div className="relative">
                  <input
                    type={showKey ? 'text' : 'password'}
                    value={apiKey}
                    onChange={e => setApiKey(e.target.value)}
                    placeholder={selectedProvider.placeholder}
                    className="w-full px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 pr-12 font-mono text-sm"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey(!showKey)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white transition-colors"
                  >
                    {showKey ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                </div>
              </div>

              {/* Azure endpoint (conditional) */}
              {provider === 'azure_openai' && (
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1.5">Azure Endpoint</label>
                  <input
                    type="text"
                    value={azureEndpoint}
                    onChange={e => setAzureEndpoint(e.target.value)}
                    placeholder="https://your-resource.openai.azure.com/"
                    className="w-full px-4 py-3 bg-white/5 border border-white/10 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 text-sm"
                  />
                </div>
              )}

              {error && (
                <div className="bg-red-500/10 border border-red-500/20 rounded-lg px-4 py-3 text-sm text-red-300">
                  {error}
                </div>
              )}

              <div className="flex gap-3">
                <button onClick={() => setStep(1)} className="flex-1 py-3 px-6 bg-white/5 hover:bg-white/10 text-slate-300 font-medium rounded-xl border border-white/10 transition-colors">
                  Back
                </button>
                <button
                  onClick={handleSave}
                  disabled={(!apiKey.trim() && !selectedProvider.keyOptional) || !modelName.trim() || (provider === 'azure_openai' && !azureEndpoint.trim()) || (selectedProvider.baseUrl === 'required' && !baseUrl.trim()) || saving}
                  className="flex-1 py-3 px-6 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-700 disabled:text-slate-500 text-white font-medium rounded-xl transition-colors flex items-center justify-center gap-2"
                >
                  {saving ? <><Loader2 size={18} className="animate-spin" /> Saving...</> : <>Save & Continue <ChevronRight size={18} /></>}
                </button>
              </div>
            </div>
          )}

          {/* ── Step 3: Success ── */}
          {step === 3 && (
            <div className="text-center space-y-6">
              <div className="inline-flex items-center justify-center w-16 h-16 rounded-2xl bg-emerald-500/20 text-emerald-400">
                <CheckCircle2 size={32} />
              </div>
              <div>
                <h2 className="text-2xl font-bold text-white">You're All Set!</h2>
                <p className="mt-2 text-slate-400">
                  Vela is configured with <strong className="text-white">{selectedProvider.label}</strong> and ready to analyze your data.
                </p>
              </div>
              <button
                onClick={onComplete}
                className="w-full py-3 px-6 bg-emerald-600 hover:bg-emerald-500 text-white font-medium rounded-xl transition-colors"
              >
                Launch Vela
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
