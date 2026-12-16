import { useState } from 'react';
import { Target, BookOpen, Users, Gavel, SlidersHorizontal, HeartPulse } from 'lucide-react';
import { GoalsTab } from './knowledge/GoalsTab';
import { GlossaryTab } from './knowledge/GlossaryTab';
import { SegmentsTab } from './knowledge/SegmentsTab';
import { DecisionsTab } from './knowledge/DecisionsTab';
import { WhatIfTab } from './knowledge/WhatIfTab';
import { DataHealthTab } from './knowledge/DataHealthTab';

const TABS = [
  { id: 'goals', label: 'Goals', icon: Target, blurb: 'Set targets and get told when a number slips.' },
  { id: 'glossary', label: 'Glossary', icon: BookOpen, blurb: 'Define your terms once so everyone gets the same answer.' },
  { id: 'segments', label: 'Segments', icon: Users, blurb: 'Save groups of customers or records and ask about them by name.' },
  { id: 'decisions', label: 'Decisions', icon: Gavel, blurb: 'Log what you decided, then check whether it worked.' },
  { id: 'whatif', label: 'What-if', icon: SlidersHorizontal, blurb: 'Try a change before you make it.' },
  { id: 'health', label: 'Data health', icon: HeartPulse, blurb: 'Know whether the data behind the answers can be trusted.' },
] as const;
type TabId = typeof TABS[number]['id'];

export function KnowledgeHub({ onAsk }: { onAsk?: (question: string) => void }) {
  const [tab, setTab] = useState<TabId>('goals');
  const active = TABS.find(t => t.id === tab)!;
  return (
    <div className="p-4 md:p-8 max-w-6xl mx-auto">
      <h1 className="text-2xl font-bold text-gray-900">Business Hub</h1>
      <p className="text-gray-700 mt-1">{active.blurb}</p>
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
      {tab === 'goals' && <GoalsTab />}
      {tab === 'glossary' && <GlossaryTab />}
      {tab === 'segments' && <SegmentsTab onAsk={onAsk} />}
      {tab === 'decisions' && <DecisionsTab />}
      {tab === 'whatif' && <WhatIfTab />}
      {tab === 'health' && <DataHealthTab />}
    </div>
  );
}
