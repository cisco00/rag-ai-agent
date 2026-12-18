import { useState } from 'react';
import { api } from '../../../lib/api';
import { MeasurePicker, useSchema } from './plain';
import { Btn, Card, ErrorNote, Field, errMsg, fmt, inputCls, TabIntro } from './ui';

interface Totals { revenue: number; variable_cost: number; profit: number; margin_pct: number | null }
interface Result {
  baseline: Totals; scenario: Totals;
  delta: { revenue: number; variable_cost: number; profit: number; profit_pct: number | null };
  sensitivity: { price_change_pct: number; profit: number }[];
  series: { baseline: { month: number; profit: number }[]; scenario: { month: number; profit: number }[] };
}

function Slider({ label, value, onChange, min, max, step = 1, suffix = '%' }:
  { label: string; value: number; onChange: (v: number) => void; min: number; max: number; step?: number; suffix?: string }) {
  return (
    <label className="block">
      <span className="flex justify-between text-sm font-medium text-gray-800"><span>{label}</span><span className="text-blue-700">{value > 0 && suffix === '%' ? '+' : ''}{value}{suffix}</span></span>
      <input type="range" className="w-full mt-1" min={min} max={max} step={step} value={value} onChange={e => onChange(Number(e.target.value))} aria-label={label} />
    </label>
  );
}

export function WhatIfTab() {
  const [fromData, setFromData] = useState(false);
  const [rev, setRev] = useState('100000'); const [vc, setVc] = useState('60000'); const [fixed, setFixed] = useState('20000');
  const [revSql, setRevSql] = useState(''); const [vcSql, setVcSql] = useState('');
  const [price, setPrice] = useState(5); const [vol, setVol] = useState(0); const [elast, setElast] = useState(-1);
  const [cost, setCost] = useState(0); const [growth, setGrowth] = useState(0); const [months, setMonths] = useState(12);
  const schema = useSchema();
  const [res, setRes] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setBusy(true); setError(null);
    try {
      setRes(await api.post<Result>('/whatif/scenario', {
        ...(fromData ? { revenue_sql: revSql || undefined, variable_cost_sql: vcSql || undefined } : { base_revenue: Number(rev), base_variable_cost: Number(vc) }),
        fixed_cost: Number(fixed), price_change_pct: price, volume_change_pct: vol, elasticity: elast,
        unit_cost_change_pct: cost, monthly_growth_pct: growth, months,
      }));
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  };

  const maxAbs = res ? Math.max(...res.sensitivity.map(s => Math.abs(s.profit)), 1) : 1;
  const up = res ? res.delta.profit >= 0 : true;

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <TabIntro id="whatif" />
      <Card className="lg:col-span-2 space-y-4 self-start">
        <h3 className="font-semibold text-gray-900">What if we…</h3>
        <Slider label="Change prices" value={price} onChange={setPrice} min={-30} max={30} />
        <Slider label="Sell more or fewer units (apart from price)" value={vol} onChange={setVol} min={-30} max={30} />
        <Slider label="Customers' reaction to price" value={elast} onChange={setElast} min={-4} max={0} step={0.1} suffix="" />
        <p className="text-xs text-gray-600 -mt-2">−1 means a 1% price rise loses 1% of sales. 0 means no reaction.</p>
        <Slider label="Unit costs change" value={cost} onChange={setCost} min={-30} max={30} />
        <Slider label="Underlying growth each month" value={growth} onChange={setGrowth} min={-5} max={10} step={0.5} />
        <Slider label="Months to look ahead" value={months} onChange={setMonths} min={1} max={36} suffix="" />
        <div className="border-t border-gray-200 pt-3 space-y-3">
          <label className="flex items-center gap-2 text-sm text-gray-800"><input type="checkbox" checked={fromData} onChange={e => setFromData(e.target.checked)} /> Take today's figures from my data</label>
          {fromData ? (
            <>
              <Field label="Monthly revenue — what counts?" hint="Say it in your own words, then pick the table">
                <MeasurePicker tables={schema.tables} loading={schema.loading} error={schema.error}
                  placeholder="Total amount of orders in the last 30 days" onChange={setRevSql} />
              </Field>
              <Field label="Monthly variable costs (optional)">
                <MeasurePicker tables={schema.tables} loading={schema.loading} error={schema.error}
                  placeholder="Total cost of goods sold in the last 30 days" onChange={setVcSql} />
              </Field>
            </>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <Field label="Monthly revenue"><input className={inputCls} type="number" value={rev} onChange={e => setRev(e.target.value)} /></Field>
              <Field label="Monthly variable cost"><input className={inputCls} type="number" value={vc} onChange={e => setVc(e.target.value)} /></Field>
            </div>
          )}
          <Field label="Monthly fixed costs"><input className={inputCls} type="number" value={fixed} onChange={e => setFixed(e.target.value)} /></Field>
        </div>
        <ErrorNote message={error} />
        <Btn onClick={run} busy={busy}>Show the effect</Btn>
      </Card>
      <div className="lg:col-span-3 space-y-4">
        {!res ? (
          <Card><p className="text-sm text-gray-700">Move the sliders and press <b>Show the effect</b>. You will see revenue, costs and profit side by side with what happens if nothing changes. These are estimates built only from the numbers and assumptions you give.</p></Card>
        ) : (
          <>
            <Card>
              <p className="text-sm text-gray-700">Over {months} months, profit would be</p>
              <p className={`text-3xl font-bold mt-1 ${up ? 'text-green-700' : 'text-red-700'}`}>
                {up ? '+' : ''}{fmt(res.delta.profit, 0)}{res.delta.profit_pct !== null && <span className="text-lg font-medium"> ({up ? '+' : ''}{res.delta.profit_pct}%)</span>}
              </p>
              <p className="text-sm text-gray-700 mt-1">versus doing nothing.</p>
              <div className="overflow-x-auto mt-4">
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-gray-700"><th className="py-1 pr-4 font-medium"></th><th className="pr-4 font-medium">If nothing changes</th><th className="pr-4 font-medium">With your changes</th></tr></thead>
                  <tbody className="text-gray-900">
                    {([['Revenue', 'revenue'], ['Variable cost', 'variable_cost'], ['Profit', 'profit']] as const).map(([l, k]) => (
                      <tr key={k} className="border-t border-gray-200"><td className="py-1.5 pr-4">{l}</td><td className="pr-4">{fmt(res.baseline[k], 0)}</td><td className="pr-4 font-medium">{fmt(res.scenario[k], 0)}</td></tr>
                    ))}
                    <tr className="border-t border-gray-200"><td className="py-1.5 pr-4">Margin</td><td className="pr-4">{res.baseline.margin_pct ?? '–'}%</td><td className="pr-4 font-medium">{res.scenario.margin_pct ?? '–'}%</td></tr>
                  </tbody>
                </table>
              </div>
            </Card>
            <Card>
              <h4 className="font-semibold text-gray-900 mb-3">How profit reacts to price alone</h4>
              <div className="space-y-2">
                {res.sensitivity.map(s => (
                  <div key={s.price_change_pct} className="flex items-center gap-3 text-sm">
                    <span className="w-14 text-gray-800">{s.price_change_pct > 0 ? '+' : ''}{s.price_change_pct}%</span>
                    <div className="flex-1 h-4 bg-gray-100 rounded overflow-hidden"><div className={`h-full ${s.profit >= 0 ? 'bg-blue-500' : 'bg-red-500'}`} style={{ width: `${Math.max(2, Math.abs(s.profit) / maxAbs * 100)}%` }} /></div>
                    <span className="w-24 text-right text-gray-900">{fmt(s.profit, 0)}</span>
                  </div>
                ))}
              </div>
            </Card>
          </>
        )}
      </div>
    </div>
  );
}
