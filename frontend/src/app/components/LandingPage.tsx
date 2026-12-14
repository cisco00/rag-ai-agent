import {
  ArrowRight, Search, FlaskConical, Lightbulb, MessageSquare, BarChart3, Wand2,
  ShieldCheck, Server, KeyRound, Users, PlayCircle, Lock, Database,
} from 'lucide-react';

interface LandingPageProps {
  onGetStarted: () => void;
}

const DEMO_FILE_ID = '1-dZiC1M3Cv8Z0O1lDqg1U3H7AO2qnh1L';
const DEMO_EMBED = `https://drive.google.com/file/d/${DEMO_FILE_ID}/preview`;
const DEMO_LINK = `https://drive.google.com/file/d/${DEMO_FILE_ID}/view`;

// Vela palette: bg #07101F, card #0D1B30, border #1B3050, accent #3D8EFF, green #3DDCA0
const card = 'bg-[#0D1B30] border border-[#1B3050] rounded-2xl';
const muted = 'text-[#A9BBD0]';
const focus = 'focus:outline-none focus-visible:ring-2 focus-visible:ring-[#3D8EFF] focus-visible:ring-offset-2 focus-visible:ring-offset-[#07101F]';

export function LandingPage({ onGetStarted }: LandingPageProps) {
  const steps = [
    {
      icon: Search, tag: 'Notice', title: 'Proactive insights',
      text: 'Vela scans your data for unusual movement and ranks what it finds by severity. Your overview opens with the biggest change and your headline metrics, each with its trend against the previous period.',
    },
    {
      icon: FlaskConical, tag: 'Explain', title: 'Investigations',
      text: 'Ask "why did revenue drop?" in plain English. Vela plans the steps, queries your data and writes a report: key findings, contributing factors, business impact and a confidence level. It runs in the background with live progress and spending limits.',
    },
    {
      icon: Lightbulb, tag: 'Act', title: 'Tracked recommendations',
      text: 'Every investigation ends with prioritised actions and the reasoning behind each. Accept, assign and follow them up, so insight does not stop at a report nobody opens.',
    },
  ];

  const noCode = [
    { icon: MessageSquare, title: 'Ask in plain English', text: 'Natural-language questions become SQL against your own database, with query history and reusable templates.' },
    { icon: BarChart3, title: 'Statistics, explained', text: 'Forecasting, anomaly detection, correlation, clustering, regression and hypothesis tests, each with a plain-language reading of the result.' },
    { icon: Wand2, title: 'Clean data, no code', text: 'A visual pipeline with 22 operations to clean, join and reshape tables, plus profiling and data-quality checks.' },
  ];

  const trust = [
    { icon: KeyRound, title: 'Bring your own AI', text: 'Use Gemini, OpenAI, Anthropic, Azure OpenAI, Groq, DeepSeek, Qwen, Mistral and others. Vela switches to a backup model when one is rate-limited.' },
    { icon: Lock, title: 'Personal data masked', text: 'Emails, phone numbers, card numbers, names and other personal identifiers are replaced with anonymous tokens before anything is sent to an AI provider.' },
    { icon: Server, title: 'Self-hosted or desktop', text: 'Run Vela in your own environment. Your database stays where it is. Only what a question needs is sent to the provider you choose.' },
    { icon: ShieldCheck, title: 'Governance built in', text: 'Per-table permissions, a data catalog, audit logs, two-factor sign-in, SSO, API keys, separate organizations and your own branding.' },
  ];

  const faqs = [
    { q: 'Where does my data go?', a: 'Your database and files stay in your own Vela environment. When you use an AI feature, Vela sends the question, table structure and the results needed to answer it to the AI provider you configured, with personal identifiers masked first. You choose the provider.' },
    { q: 'Which AI models can I use?', a: 'Gemini, OpenAI, Anthropic, Azure OpenAI, Groq, DeepSeek, Qwen, Mistral, OpenRouter and any OpenAI-compatible service, including a model you host yourself. Vela finds the models your key can use.' },
    { q: 'Can I run it on my own servers?', a: 'Yes. Vela can be self-hosted with Docker or run as a desktop app. The demo above shows a self-hosted install from start to finish.' },
    { q: 'Do I need to know SQL?', a: 'No. Ask in plain English and Vela writes and runs the query. If you do know SQL, you can read and edit what it wrote.' },
  ];

  return (
    <div id="top" className="min-h-screen bg-[#07101F] text-[#DCE8F4]" style={{ fontFamily: 'Inter, system-ui, sans-serif' }}>
      {/* Navigation */}
      <header className="sticky top-0 z-50 border-b border-[#16294A] bg-[#07101F]/90 backdrop-blur">
        <nav className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between" aria-label="Main">
          <a href="#top" className={`flex items-center gap-2.5 rounded ${focus}`} aria-label="Vela home">
            <img src="/vela-logo.svg" alt="" width={36} height={36} className="size-9 rounded-[10px]" />
            <span className="text-xl font-bold tracking-wide">VELA</span>
          </a>
          <div className="hidden md:flex items-center gap-7 text-sm">
            <a href="#how" className={`${muted} hover:text-white rounded ${focus}`}>How it works</a>
            <a href="#demo" className={`${muted} hover:text-white rounded ${focus}`}>Demo</a>
            <a href="#audiences" className={`${muted} hover:text-white rounded ${focus}`}>For teams</a>
            <a href="#trust" className={`${muted} hover:text-white rounded ${focus}`}>Security</a>
            <a href="#faq" className={`${muted} hover:text-white rounded ${focus}`}>FAQ</a>
          </div>
          <button onClick={onGetStarted} className={`px-4 py-2 text-sm font-semibold rounded-lg bg-[#3D8EFF] text-[#07101F] hover:bg-[#5BA0FF] ${focus}`}>
            Sign in / Get started
          </button>
        </nav>
      </header>

      {/* Hero */}
      <section className="max-w-6xl mx-auto px-4 sm:px-6 pt-16 sm:pt-24 pb-14 flex flex-col gap-6">
        <span className="text-xs sm:text-sm tracking-[0.14em] uppercase font-semibold text-[#3DDCA0]">Vela · AI analytics</span>
        <h1 className="text-4xl sm:text-5xl lg:text-6xl font-bold leading-[1.08] max-w-4xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>
          An AI analyst that finds what changed, explains why, and tells you what to do.
        </h1>
        <p className={`text-lg sm:text-xl max-w-2xl ${muted}`}>
          Connect your database or upload a file. Vela watches your numbers, investigates the causes behind a swing, and turns the findings into actions your team can track. It works with the AI provider you choose.
        </p>
        <div className="flex flex-wrap gap-3 pt-2">
          <button onClick={onGetStarted} className={`inline-flex items-center gap-2 px-6 py-3.5 rounded-xl font-semibold bg-[#3D8EFF] text-[#07101F] hover:bg-[#5BA0FF] ${focus}`}>
            Get started <ArrowRight size={18} aria-hidden />
          </button>
          <a href="#demo" className={`inline-flex items-center gap-2 px-6 py-3.5 rounded-xl font-medium border border-[#28405F] hover:bg-[#0D1B30] ${focus}`}>
            <PlayCircle size={18} aria-hidden /> Watch the demo
          </a>
        </div>
      </section>

      {/* Demo */}
      <section id="demo" className="max-w-5xl mx-auto px-4 sm:px-6 pb-20 scroll-mt-20">
        <div className={`${card} p-2 sm:p-3`}>
          <div className="relative w-full overflow-hidden rounded-xl bg-black" style={{ aspectRatio: '16 / 9' }}>
            <iframe
              src={DEMO_EMBED}
              title="Vela product demo"
              className="absolute inset-0 w-full h-full border-0"
              allow="autoplay; fullscreen"
              allowFullScreen
              loading="lazy"
            />
          </div>
        </div>
        <p className={`text-sm mt-3 text-center ${muted}`}>
          Video not loading? <a href={DEMO_LINK} target="_blank" rel="noopener noreferrer" className="text-[#3D8EFF] underline">Open the demo in a new tab</a>.
        </p>
      </section>

      {/* How it works */}
      <section id="how" className="max-w-6xl mx-auto px-4 sm:px-6 pb-20 scroll-mt-20">
        <h2 className="text-3xl sm:text-4xl font-semibold mb-10 max-w-3xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>
          From a surprise in the numbers to a decision, in one place
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {steps.map(({ icon: Icon, tag, title, text }, i) => (
            <div key={title} className={`${card} p-7 flex flex-col gap-3`}>
              <div className="flex items-center gap-3">
                <span className="w-10 h-10 rounded-xl bg-[#3D8EFF]/15 text-[#3D8EFF] flex items-center justify-center"><Icon size={20} aria-hidden /></span>
                <span className="text-xs font-semibold tracking-[0.1em] uppercase text-[#3D8EFF]">{i + 1} · {tag}</span>
              </div>
              <h3 className="text-2xl font-semibold" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>{title}</h3>
              <p className={muted}>{text}</p>
            </div>
          ))}
        </div>
      </section>

      {/* No-code analysis */}
      <section className="bg-[#0A1626] border-y border-[#16294A]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-20">
          <h2 className="text-3xl sm:text-4xl font-semibold mb-3 max-w-3xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>
            Analysis without writing code
          </h2>
          <p className={`text-lg mb-10 max-w-2xl ${muted}`}>Everyone on the team can work with the data, not only the person who knows SQL.</p>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-8">
            {noCode.map(({ icon: Icon, title, text }) => (
              <div key={title} className="flex flex-col gap-2">
                <Icon size={22} className="text-[#3DDCA0]" aria-hidden />
                <h3 className="text-xl font-semibold text-[#3DDCA0]" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>{title}</h3>
                <p className={muted}>{text}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Two audiences */}
      <section id="audiences" className="max-w-6xl mx-auto px-4 sm:px-6 py-20 scroll-mt-20">
        <h2 className="text-3xl sm:text-4xl font-semibold mb-10 max-w-3xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>
          Start alone, grow into the whole organization
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          <div className={`${card} p-8 flex flex-col gap-4`}>
            <span className="w-10 h-10 rounded-xl bg-[#3DDCA0]/15 text-[#3DDCA0] flex items-center justify-center"><Users size={20} aria-hidden /></span>
            <h3 className="text-2xl font-semibold" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>For individuals and small teams</h3>
            <ul className={`space-y-2 ${muted}`}>
              <li>Upload a spreadsheet or connect a database and ask your first question in minutes.</li>
              <li>No SQL, no setup of dashboards before you get an answer.</li>
              <li>Insights and anomalies surface on their own, so you notice problems early.</li>
            </ul>
            <button onClick={onGetStarted} className={`mt-2 self-start inline-flex items-center gap-2 px-5 py-3 rounded-xl font-semibold bg-[#3D8EFF] text-[#07101F] hover:bg-[#5BA0FF] ${focus}`}>
              Get started <ArrowRight size={16} aria-hidden />
            </button>
          </div>
          <div className={`${card} p-8 flex flex-col gap-4`}>
            <span className="w-10 h-10 rounded-xl bg-[#3D8EFF]/15 text-[#3D8EFF] flex items-center justify-center"><ShieldCheck size={20} aria-hidden /></span>
            <h3 className="text-2xl font-semibold" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>For organizations</h3>
            <ul className={`space-y-2 ${muted}`}>
              <li>Deploy on your own servers with Docker, or run the desktop app.</li>
              <li>Choose and switch AI providers, including a model you host yourself.</li>
              <li>SSO, two-factor sign-in, per-table permissions, audit logs and separate workspaces.</li>
              <li>Personal identifiers masked before any data reaches an AI provider.</li>
            </ul>
            <a href="#selfhost" className={`mt-2 self-start inline-flex items-center gap-2 px-5 py-3 rounded-xl font-medium border border-[#28405F] hover:bg-[#07101F] ${focus}`}>
              See a self-hosted install <ArrowRight size={16} aria-hidden />
            </a>
          </div>
        </div>
      </section>

      {/* Self-hosting video */}
      <section id="selfhost" className="max-w-6xl mx-auto px-4 sm:px-6 pb-20 scroll-mt-20">
        <div className="flex flex-col gap-3 mb-6 max-w-2xl">
          <h2 className="text-3xl font-semibold" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>Self-hosted in three steps</h2>
          <p className={muted}>Clone, configure, start. A short walkthrough of an on-premise deployment, from prerequisites to a running Vela.</p>
        </div>
        <div className={`${card} p-2 sm:p-3 max-w-5xl`}>
          <video className="w-full rounded-xl bg-black" style={{ aspectRatio: '16 / 9' }} controls preload="metadata" poster="/vela-onprem-poster.jpg" playsInline aria-label="Vela on-premise deployment walkthrough">
            <source src="/vela-onprem.mp4" type="video/mp4" />
          </video>
        </div>
      </section>

      {/* Trust */}
      <section id="trust" className="bg-[#0A1626] border-y border-[#16294A] scroll-mt-20">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-20">
          <h2 className="text-3xl sm:text-4xl font-semibold mb-3 max-w-3xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>
            Your data, your AI provider, your rules
          </h2>
          <p className={`text-lg mb-10 max-w-2xl ${muted}`}>Built for teams that have to answer questions from security and procurement.</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
            {trust.map(({ icon: Icon, title, text }) => (
              <div key={title} className={`${card} p-6 flex flex-col gap-3`}>
                <Icon size={22} className="text-[#3D8EFF]" aria-hidden />
                <h3 className="text-lg font-semibold" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>{title}</h3>
                <p className={`text-sm ${muted}`}>{text}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* FAQ */}
      <section id="faq" className="max-w-6xl mx-auto px-4 sm:px-6 py-20 scroll-mt-20">
        <h2 className="text-3xl font-semibold mb-8" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif" }}>Questions</h2>
        <div className="max-w-3xl divide-y divide-[#1B3050] border-y border-[#1B3050]">
          {faqs.map(({ q, a }) => (
            <details key={q} className="group py-4">
              <summary className={`cursor-pointer list-none flex items-center justify-between gap-4 font-medium rounded ${focus}`}>
                {q}<span className="text-[#3D8EFF] group-open:rotate-45 transition-transform text-xl leading-none" aria-hidden>+</span>
              </summary>
              <p className={`mt-3 ${muted}`}>{a}</p>
            </details>
          ))}
        </div>
      </section>

      {/* Closing CTA */}
      <section className="max-w-6xl mx-auto px-4 sm:px-6 pb-20">
        <div className={`${card} px-6 sm:px-10 py-12 flex flex-col gap-4 items-start`}>
          <Database size={24} className="text-[#3DDCA0]" aria-hidden />
          <h2 className="text-3xl font-semibold max-w-2xl" style={{ fontFamily: "'Space Grotesk', Inter, sans-serif", textWrap: 'balance' }}>See Vela on your own data</h2>
          <p className={`text-lg max-w-xl ${muted}`}>Connect a database or import a file and ask your first question.</p>
          <div className="flex flex-wrap gap-3">
            <button onClick={onGetStarted} className={`inline-flex items-center gap-2 px-6 py-3.5 rounded-xl font-semibold bg-[#3D8EFF] text-[#07101F] hover:bg-[#5BA0FF] ${focus}`}>
              Get started <ArrowRight size={18} aria-hidden />
            </button>
            <a href="#demo" className={`inline-flex items-center gap-2 px-6 py-3.5 rounded-xl font-medium border border-[#28405F] hover:bg-[#07101F] ${focus}`}>
              <PlayCircle size={18} aria-hidden /> Watch the demo
            </a>
          </div>
        </div>
      </section>

      <footer className="border-t border-[#16294A]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-8 flex flex-wrap items-center justify-between gap-3 text-sm text-[#8CA0B8]">
          <span className="flex items-center gap-2.5 font-semibold text-[#DCE8F4] tracking-wide">
            <img src="/vela-logo.svg" alt="" width={28} height={28} className="size-7 rounded-lg" />VELA
          </span>
          <span>© 2026 Vela. All rights reserved.</span>
        </div>
      </footer>
    </div>
  );
}
