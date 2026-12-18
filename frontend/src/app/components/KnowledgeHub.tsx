import { useState } from 'react';
import { Target, BookOpen, Users, Gavel, SlidersHorizontal, HeartPulse, Compass } from 'lucide-react';
import { GoalsTab } from './knowledge/GoalsTab';
import { GlossaryTab } from './knowledge/GlossaryTab';
import { SegmentsTab } from './knowledge/SegmentsTab';
import { DecisionsTab } from './knowledge/DecisionsTab';
import { WhatIfTab } from './knowledge/WhatIfTab';
import { DataHealthTab } from './knowledge/DataHealthTab';
import { StartHere } from './knowledge/StartHere';
import { SECTIONS, sectionById } from './knowledge/copy';

const ICONS = { health: HeartPulse, glossary: BookOpen, segments: Users, goals: Target, decisions: Gavel, whatif: SlidersHorizontal };
const TABS = [
  { id: 'start', label: 'Start here', icon: Compass, blurb: 'Teach Vela how your business works, in plain words. Nothing here is required.' },
  ...SECTIONS.map(s => ({ id: s.id, label: s.label, icon: ICONS[s.id], blurb: s.question })),
] as { id: string; label: string; icon: typeof Compass; blurb: string }[];
const STORE = 'vela_hub_tab';

export function KnowledgeHub({ onAsk }: { onAsk?: (question: string) => void }) {
  const [tab, setTabRaw] = useState<string>(() => {
    try { const t = localStorage.getItem(STORE); return t && TABS.some(x => x.id === t) ? t : 'start'; } catch { return 'start'; }
  });
  const setTab = (id: string) => { setTabRaw(id); try { localStorage.setItem(STORE, id); } catch { /* ignore */ } };
  const active = TABS.find(t => t.id === tab)!;
  return (
    <div className="p-4 md:p-8 max-w-6xl mx-auto">
      <h1 className="text-2xl font-bold text-gray-900">Business Hub</h1>
      <p className="text-gray-700 mt-1">{tab === 'start' ? active.blurb : sectionById(tab)?.what ?? active.blurb}</p>
      <div role="tablist" aria-label="Business Hub sections" className="flex gap-1 overflow-x-auto border-b border-gray-200 mt-5 mb-6">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button
            key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium whitespace-nowrap border-b-2 -mb-px ${tab === id ? 'border-blue-600 text-blue-700' : 'border-transparent text-gray-700 hover:text-gray-900'}`}
          >
            <Icon className="size-4" aria-hidden />{label}
          </button>
        ))}
      </div>
      {tab === 'start' && <StartHere onOpen={setTab} onAsk={onAsk} />}
      {tab === 'goals' && <GoalsTab />}
      {tab === 'glossary' && <GlossaryTab />}
      {tab === 'segments' && <SegmentsTab onAsk={onAsk} />}
      {tab === 'decisions' && <DecisionsTab />}
      {tab === 'whatif' && <WhatIfTab />}
      {tab === 'health' && <DataHealthTab />}
    </div>
  );
}
