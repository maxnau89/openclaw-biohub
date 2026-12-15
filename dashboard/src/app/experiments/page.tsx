'use client';

import { useEffect, useState } from 'react';
import { apiUrl } from '@/lib/fetcher';
import { GlassCard, CardHeader } from '@/components/cards/GlassCard';
import { FlaskConical } from 'lucide-react';
import {
  eveningState, formatChance, hasEnoughData, intervalBar, scaleFor, verdictStyle,
} from '@/lib/experiment-view';

// All UI copy in one place so it can be localised later.
const T = {
  title: 'Experimente',
  checkin: 'Check-in',
  back: '← Zurück zu Health',
  loading: 'Lade Experimente …',
  unauthorized: 'Nicht autorisiert',
  failed: 'Experimente nicht verfügbar.',
  emptyTitle: 'Noch kein Experiment',
  emptyHint: 'Starte eines mit:',
  emptyCmd: 'biohub experiment start --item <ID> --days 28',
  day: 'Tag',
  adherence: 'Eingehalten',
  adherenceWarn: 'Achtung: unter 80 % eingehalten, Ergebnis unsicher',
  overall: 'Gesamt',
  provisional: 'vorläufig',
  itemInactive: 'Item inaktiv',
  primary: 'Haupt-Messwert',
  chance: 'Chance auf Verbesserung',
  carryFlagged: 'Achtung: möglicher Übertrag auf den Folgeabend',
  carryNot: 'Übertrag nicht prüfbar (zu wenige Abende)',
  missing: 'Abende ohne Messwert',
  evenings: 'Abende',
  on: 'AN',
  off: 'AUS',
  tip: (n: number) => `Tipp: um ${n} Abende verlängern — `,
  tipCmd: (id: number, n: number) => `biohub experiment extend ${id}${n === 28 ? '' : ` --days ${n}`}`,
  source: 'Quelle',
  noMedical: 'Keine medizinische Beratung.',
  status: { running: 'läuft', finished: 'beendet', stopped: 'abgebrochen' } as Record<string, string>,
  legendOk: 'eingehalten',
  legendBad: 'nicht eingehalten',
  legendPending: 'offen',
};

interface ScheduleDay { date: string; arm: 'on' | 'off'; answered: boolean; adherent: boolean }
interface StatusRow {
  id: number; name: string; item_label: string | null; item_active?: boolean; status: string;
  start_date: string; end_date: string; day: number; days: number;
  adherence: number | null; schedule?: ScheduleDay[];
}
interface Outcome {
  key: string; label: string; unit: string | null; effect: number | null;
  ci90: [number, number] | null; p_good: number | null; verdict: string;
  primary?: boolean; lower_is_better?: boolean; carryover?: string; n_on?: number; n_off?: number;
  enough_data?: boolean;
}
interface Report {
  experiment: { id: number }; source: string | null;
  evenings: { on: number; off: number; missing_outcome: number };
  adherence: number | null; adherence_warning: boolean;
  outcomes: Outcome[]; overall_verdict: string; hint: string | null;
  extend_evenings?: number | null; provisional?: boolean;
}
type ReportOrError = Report | { id: number; error: string };
interface Payload { status: StatusRow[]; reports: ReportOrError[] }

const pct = (x: number) => `${Math.round(x * 100)} %`;
const signed = (x: number) => `${x >= 0 ? '+' : '−'}${Math.abs(x).toFixed(1)}`;
const isReport = (r: ReportOrError): r is Report => 'outcomes' in r;
const todayIso = () => new Date().toLocaleDateString('sv-SE');

function ScheduleStrip({ schedule }: { schedule: ScheduleDay[] }) {
  const today = todayIso();
  return (
    <div>
      <div className="flex flex-wrap gap-1">
        {schedule.map((e) => {
          const st = eveningState(e, today);
          const arm = e.arm === 'on' ? 'bg-emerald-500/30 text-emerald-300' : 'bg-white/[0.08] text-white/50';
          const mark = st === 'adherent' ? '✓' : st === 'not-adherent' ? '✗' : '·';
          const markCol = st === 'adherent' ? 'text-emerald-300' : st === 'not-adherent' ? 'text-red-400' : 'text-white/30';
          return (
            <div key={e.date} title={`${e.date} · ${e.arm === 'on' ? T.on : T.off}`}
              className={`w-7 rounded text-center text-[9px] leading-tight py-0.5 ${arm}`}>
              <div>{e.arm === 'on' ? T.on : T.off}</div>
              <div className={markCol}>{mark}</div>
            </div>
          );
        })}
      </div>
      <p className="text-[10px] text-white/30 mt-1.5">
        ✓ {T.legendOk} · ✗ {T.legendBad} · · {T.legendPending}
      </p>
    </div>
  );
}

function OutcomeRow({ o, provisional }: { o: Outcome; provisional: boolean }) {
  const v = verdictStyle(o.verdict);
  const bar = intervalBar(o.ci90, o.effect, scaleFor(o));
  const unit = o.unit ? ` ${o.unit}` : '';
  const goodRight = !o.lower_is_better;
  const hasData = hasEnoughData(o);
  return (
    <div className="py-3 border-t border-white/[0.06]">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm text-white/80">
          {o.label}
          {o.primary && <span className="ml-2 text-[10px] text-white/40">({T.primary})</span>}
        </span>
        <span className={`text-sm font-medium ${v.colour}`}>
          {provisional && <span className="text-[10px] font-normal text-white/40 mr-1.5">{T.provisional}</span>}
          {v.label}
        </span>
      </div>
      {hasData ? (
        <>
          <div className="flex items-baseline justify-between text-xs text-white/50 mt-1">
            <span>
              {signed(o.effect as number)}{unit}
              <span className="text-white/30"> (90 %: {signed(o.ci90![0])} bis {signed(o.ci90![1])})</span>
            </span>
            {o.p_good != null && <span>{T.chance} {formatChance(o.p_good)}</span>}
          </div>
          <div className="relative h-2 mt-2 rounded bg-white/[0.04]">
            <div className="absolute inset-y-0 rounded"
              style={{ left: `${bar.left}%`, width: `${Math.max(bar.width, 0.8)}%`,
                background: 'rgba(148,163,184,0.35)' }} />
            {/* good side tint */}
            <div className="absolute inset-y-0 pointer-events-none"
              style={{ left: goodRight ? '50%' : '0%', width: '50%', background: 'rgba(16,185,129,0.08)' }} />
            <div className="absolute -inset-y-0.5 w-px bg-white/60" style={{ left: `${bar.zero}%` }} />
            {bar.pointLeft != null && (
              <div className="absolute top-1/2 w-2 h-2 -mt-1 -ml-1 rounded-full bg-white"
                style={{ left: `${bar.pointLeft}%` }} />
            )}
          </div>
        </>
      ) : (
        <p className="text-xs text-white/40 mt-1">
          {T.on} {o.n_on ?? 0} / {T.off} {o.n_off ?? 0} {T.evenings}
        </p>
      )}
      {hasData && o.carryover === 'flagged' && <p className="text-xs text-amber-400 mt-1">{T.carryFlagged}</p>}
      {hasData && o.carryover === 'not_testable' && <p className="text-[10px] text-white/25 mt-1">{T.carryNot}</p>}
    </div>
  );
}

function ReportBlock({ r }: { r: Report }) {
  const v = verdictStyle(r.overall_verdict);
  const provisional = !!r.provisional;
  return (
    <div className="mt-5">
      <p className="text-base">
        <span className="text-white/60">{T.overall}{provisional ? ` (${T.provisional})` : ''}: </span>
        <span className={`font-semibold ${v.colour}`}>{v.label}</span>
        <span className="text-[10px] text-white/40 ml-2">({T.primary})</span>
      </p>
      <div className="mt-2">
        {r.outcomes.map((o) => <OutcomeRow key={o.key} o={o} provisional={provisional} />)}
      </div>
      <div className="text-xs text-white/40 space-y-1 mt-2">
        {r.adherence_warning && <p className="text-amber-400">{T.adherenceWarn}</p>}
        {r.hint && r.extend_evenings != null && (
          <p className="text-white/60">
            {T.tip(r.extend_evenings)}
            <code className="text-white/80">{T.tipCmd(r.experiment.id, r.extend_evenings)}</code>
          </p>
        )}
        <p>
          {T.evenings}: {T.on} {r.evenings.on} / {T.off} {r.evenings.off} · {T.missing}: {r.evenings.missing_outcome}
          {r.source ? ` · ${T.source}: ${r.source}` : ''}
        </p>
      </div>
    </div>
  );
}

function ExperimentCard({ s, report }: { s: StatusRow; report?: ReportOrError }) {
  return (
    <GlassCard className="mb-4">
      <CardHeader icon={<FlaskConical size={14} />} title={s.name || s.item_label || `#${s.id}`}
        badge={
          <span className="flex items-center gap-2">
            {s.item_active === false && (
              <span className="text-[10px] rounded px-1.5 py-0.5 bg-amber-500/15 text-amber-300">{T.itemInactive}</span>
            )}
            <span className="text-xs text-white/50">{T.status[s.status] ?? s.status}</span>
          </span>
        } />
      <p className="text-xs text-white/50 mb-3">
        {s.item_label ? `${s.item_label} · ` : ''}{T.day} {s.day}/{s.days} · {s.start_date} – {s.end_date}
        {s.adherence != null && ` · ${T.adherence} ${pct(s.adherence)}`}
      </p>
      {s.schedule && s.schedule.length > 0 && <ScheduleStrip schedule={s.schedule} />}
      {report && (isReport(report)
        ? <ReportBlock r={report} />
        : <p className="text-xs text-red-400 mt-4">{T.failed}</p>)}
    </GlassCard>
  );
}

export default function ExperimentsPage() {
  const [data, setData] = useState<Payload | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const initData = (window as unknown as { Telegram?: { WebApp?: { initData?: string } } })
          .Telegram?.WebApp?.initData;
        const res = await fetch(apiUrl('/api/experiments'),
          { headers: initData ? { 'X-Telegram-Init-Data': initData } : {} });
        if (res.status === 401) throw new Error(T.unauthorized);
        if (!res.ok) throw new Error(T.failed);
        const json = (await res.json()) as Payload;
        if (alive) setData(json);
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : T.failed);
      }
    })();
    return () => { alive = false; };
  }, []);

  const shown = data?.status.filter((s) => s.status === 'running' || s.status === 'finished') ?? [];
  const reportFor = (id: number) =>
    data?.reports.find((r) => (isReport(r) ? r.experiment.id : r.id) === id);

  return (
    <div className="max-w-3xl mx-auto">
      <div className="flex items-center justify-between mb-5">
        <div>
          <a href={apiUrl('/health')} className="text-xs text-white/40 hover:text-white/70">{T.back}</a>
          <h1 className="text-lg font-semibold text-white/90">{T.title}</h1>
        </div>
        <a href={apiUrl('/checkin')} className="text-xs text-white/50 hover:text-white/80">{T.checkin}</a>
      </div>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {!error && !data && <p className="text-sm text-white/40">{T.loading}</p>}
      {data && shown.length === 0 && (
        <GlassCard>
          <p className="text-sm text-white/80">{T.emptyTitle}</p>
          <p className="text-xs text-white/50 mt-2">{T.emptyHint}</p>
          <code className="block text-xs mt-1 text-white/70">{T.emptyCmd}</code>
        </GlassCard>
      )}
      {[...shown].reverse().map((s) => <ExperimentCard key={s.id} s={s} report={reportFor(s.id)} />)}
      <p className="text-[10px] text-white/30 mt-6">{T.noMedical}</p>
    </div>
  );
}
