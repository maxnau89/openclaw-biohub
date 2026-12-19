'use client';

import { useEffect, useMemo, useState } from 'react';
import { apiUrl } from '@/lib/fetcher';
import { GlassCard, CardHeader } from '@/components/cards/GlassCard';
import { Dumbbell, AlertTriangle, ListChecks } from 'lucide-react';
import {
  BODY_SILHOUETTES, MUSCLE_GROUPS, MUSCLE_MAP_VIEWBOX, MUSCLE_PATHS,
  type BodySide, type MuscleGroup,
} from './muscle-map/paths';
import {
  SCALE_MAX, averageSets, defaultWeekIndex, fmtSets, heat, setsFor,
  type TrainingVolume, type VolumeMode, type VolumeWeek,
} from '@/lib/training-volume';

function weekLabel(w: VolumeWeek): string {
  const d = new Date(`${w.week_start}T00:00:00`);
  return `${w.week.slice(-3)} · ${d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' })}`;
}

function Figure({ side, week, mode, onHover }: {
  side: BodySide; week: VolumeWeek | undefined; mode: VolumeMode;
  onHover: (m: MuscleGroup | null) => void;
}) {
  const s = BODY_SILHOUETTES[side];
  return (
    <svg viewBox={MUSCLE_MAP_VIEWBOX} className="h-[340px] w-auto" role="img"
      aria-label={side === 'front' ? 'Front view' : 'Back view'}>
      <path d={s.body} fill="#ffffff" fillOpacity={0.03} stroke="#ffffff" strokeOpacity={0.18} strokeWidth={1.2} />
      <path d={s.head} fill="#ffffff" fillOpacity={0.03} stroke="#ffffff" strokeOpacity={0.18} strokeWidth={1.2} />
      {s.ears.map((d, i) => <path key={`e${i}`} d={d} fill="none" stroke="#ffffff" strokeOpacity={0.18} />)}
      {s.accents.map((d, i) => <path key={`a${i}`} d={d} fill="none" stroke="#ffffff" strokeOpacity={0.1} />)}
      {(Object.keys(MUSCLE_PATHS[side]) as MuscleGroup[]).map(m => {
        const n = setsFor(week, m, mode);
        const h = heat(n);
        return (
          <g key={m} onMouseEnter={() => onHover(m)} onMouseLeave={() => onHover(null)}>
            <title>{`${m}: ${fmtSets(n)} sets`}</title>
            {(MUSCLE_PATHS[side][m] ?? []).map((d, i) => (
              <path key={i} d={d} fill={h.fill} fillOpacity={h.opacity}
                stroke="#ffffff" strokeOpacity={0.22} strokeWidth={0.8} strokeLinejoin="round" />
            ))}
          </g>
        );
      })}
    </svg>
  );
}

export function TrainingTab() {
  const [data, setData] = useState<TrainingVolume | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<VolumeMode>('fractional');
  const [weekIdx, setWeekIdx] = useState<number | null>(null);
  const [hover, setHover] = useState<MuscleGroup | null>(null);

  useEffect(() => {
    fetch(apiUrl('/api/training-volume?weeks=8'))
      .then(r => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((d: TrainingVolume) => { setData(d); setWeekIdx(defaultWeekIndex(d.weeks)); })
      .catch(e => setError(e instanceof Error ? e.message : 'error'));
  }, []);

  const week = data && weekIdx != null ? data.weeks[weekIdx] : undefined;
  const labelDe = useMemo(
    () => Object.fromEntries((data?.muscles ?? []).map(m => [m.name, m.name_de])), [data]);

  if (error) return <GlassCard><p className="text-sm text-red-400">Training volume unavailable ({error}).</p></GlassCard>;
  if (!data || !week) return <div className="text-white/30 text-sm">Loading…</div>;

  // All 16 muscles, untrained ones included: a visible 0 is the point.
  const rows = MUSCLE_GROUPS;

  return (
    <div className="space-y-4">
      <GlassCard>
        <CardHeader icon={<Dumbbell size={16} />} title="Sets per muscle"
          badge={
            <div className="flex gap-1 text-xs">
              {(['fractional', 'direct'] as VolumeMode[]).map(m => (
                <button key={m} type="button" onClick={() => setMode(m)}
                  className={`px-2.5 py-1 rounded-lg border ${mode === m ? 'bg-white/[0.08] border-white/[0.12] text-white/85' : 'border-transparent text-white/35 hover:text-white/60'}`}>
                  {m === 'fractional' ? 'Primary + ½ secondary' : 'Primary only'}
                </button>
              ))}
            </div>
          } />
        <div className="flex flex-wrap gap-1 mb-4">
          {data.weeks.map((w, i) => (
            <button key={w.week} type="button" onClick={() => setWeekIdx(i)}
              className={`px-2 py-1 rounded-lg text-[11px] border ${i === weekIdx ? 'bg-white/[0.08] border-white/[0.12] text-white/85' : 'border-white/[0.04] text-white/35 hover:text-white/60'}`}>
              {weekLabel(w)}{w.partial ? ' ·' : ''}
            </button>
          ))}
        </div>
        <div className="flex flex-col lg:flex-row gap-6 items-start">
          <div className="flex gap-2 justify-center">
            <Figure side="front" week={week} mode={mode} onHover={setHover} />
            <Figure side="back" week={week} mode={mode} onHover={setHover} />
          </div>
          <div className="flex-1 min-w-0 text-sm">
            <div className="text-white/50 text-xs mb-2">
              {week.week}{week.partial ? ' (running)' : ''} · {week.sessions} session{week.sessions === 1 ? '' : 's'} · {week.sets} sets
              {week.unmapped_sets > 0 && <span className="text-amber-400"> · {week.unmapped_sets} unmapped</span>}
            </div>
            <div className="h-6 text-white/80 mb-1">
              {hover ? `${hover} (${labelDe[hover] ?? hover}): ${fmtSets(setsFor(week, hover, mode))} sets` : ' '}
            </div>
            <div className="flex items-center gap-2 text-[11px] text-white/40">
              <span>0</span>
              <div className="h-2 w-40 rounded" style={{ background: `linear-gradient(90deg, ${heat(0.01).fill}, ${heat(SCALE_MAX).fill})` }} />
              <span>{SCALE_MAX}+ sets / week</span>
            </div>
          </div>
        </div>
      </GlassCard>

      <GlassCard delay={0.05}>
        <CardHeader icon={<ListChecks size={16} />} title="Last 8 weeks" />
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead>
              <tr className="text-white/35">
                <th className="text-left font-medium py-1 pr-3">Muscle</th>
                {data.weeks.map((w, i) => (
                  <th key={w.week} className={`text-right font-medium px-1.5 ${i === weekIdx ? 'text-white/70' : ''}`}>
                    {w.week.slice(-3)}{w.partial ? '*' : ''}
                  </th>
                ))}
                <th className="text-right font-medium pl-3">Ø</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(m => {
                const avg = averageSets(data.weeks, m, mode);
                return (
                  <tr key={m} className={`border-t border-white/[0.04] ${hover === m ? 'bg-white/[0.04]' : ''}`}
                    onMouseEnter={() => setHover(m)} onMouseLeave={() => setHover(null)}>
                    <td className="py-1 pr-3 text-white/70 whitespace-nowrap">{m} <span className="text-white/30">{labelDe[m]}</span></td>
                    {data.weeks.map(w => {
                      const n = setsFor(w, m, mode);
                      const h = heat(n);
                      return (
                        <td key={w.week} className="text-right px-1.5 text-white/80"
                          style={{ backgroundColor: n > 0 ? `${h.fill}${Math.round(h.opacity * 0.45 * 255).toString(16).padStart(2, '0')}` : undefined }}>
                          {fmtSets(n)}
                        </td>
                      );
                    })}
                    <td className="text-right pl-3 text-white/60">{avg == null ? '–' : fmtSets(Math.round(avg * 10) / 10)}</td>
                  </tr>
                );
              })}
              <tr className="border-t border-white/[0.08] text-white/40">
                <td className="py-1 pr-3">Sessions</td>
                {data.weeks.map(w => <td key={w.week} className="text-right px-1.5">{w.sessions}</td>)}
                <td />
              </tr>
            </tbody>
          </table>
        </div>
        <p className="text-[11px] text-white/30 mt-2">
          * week still running. Ø = complete weeks with at least one session.
          {mode === 'fractional' ? ' A set counts 1 for each primary muscle and ½ for each secondary muscle.' : ' A set counts 1 for each primary muscle.'}
        </p>
      </GlassCard>

      {(data.unmapped.length > 0 || data.excluded_approx_rows > 0) && (
        <GlassCard delay={0.1}>
          <CardHeader icon={<AlertTriangle size={16} />} title="Not counted" />
          {data.unmapped.length > 0 && (
            <p className="text-xs text-amber-400/90 mb-1">
              No muscle mapping: {data.unmapped.map(u => `${u.exercise} (${u.sets})`).join(', ')}.
              {' '}Map with <code className="text-white/60">biohub training map &quot;NAME&quot; SLUG</code>.
            </p>
          )}
          {data.excluded_approx_rows > 0 && (
            <p className="text-xs text-white/40">{data.excluded_approx_rows} entries without an exact date are left out.</p>
          )}
        </GlassCard>
      )}

      <GlassCard delay={0.15}>
        <CardHeader icon={<ListChecks size={16} />} title="Exercise mapping (8 weeks)" />
        <div className="grid gap-1 text-xs">
          {data.exercises.map(e => (
            <div key={e.exercise} className="flex flex-wrap gap-x-2 border-t border-white/[0.04] pt-1">
              <span className="text-white/80 min-w-[12rem]">{e.exercise}</span>
              <span className="text-white/40">→ {e.name}{e.match === 'auto' ? ' (auto)' : ''}</span>
              <span className="text-white/30">· {e.primary.join(', ')}{e.secondary.length ? ` / ½ ${e.secondary.join(', ')}` : ''}</span>
              <span className="ml-auto text-white/50 tabular-nums">{e.sets} sets</span>
            </div>
          ))}
        </div>
        <p className="text-[11px] text-white/25 mt-3">
          {data.attribution} ({data.release}). Muscle map: MoveKit muscle-map, MIT.
        </p>
      </GlassCard>
    </div>
  );
}
