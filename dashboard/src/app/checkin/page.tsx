'use client';

import Script from 'next/script';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { apiUrl } from '@/lib/fetcher';
import {
  formToAnswers, headerText, isInsideTelegram, proposalToForm, stepDose,
  type FormRow, type Proposal,
} from '@/lib/checkin-form';

// All UI copy in one place so it can be localised later.
const T = {
  loading: 'Lade Vorschlag …',
  save: 'Speichern',
  saving: 'Speichere …',
  saved: 'Gespeichert ✓',
  retry: 'Erneut versuchen',
  unauthorized: 'Nicht autorisiert — bitte aus Telegram öffnen',
  failed: 'Das hat nicht geklappt — bitte nochmal versuchen.',
  already: 'bereits gespeichert',
  noItems: 'Keine aktiven Check-in-Punkte.',
  unsure: 'Unsicher',
  experiment: 'Experiment',
  doseLess: 'Dosis verringern',
  doseMore: 'Dosis erhöhen',
  armOff: 'AUS',
  armOn: 'AN',
  tonight: (label: string, arm: string, day: number, days: number) =>
    `Experiment ${label}: heute Abend ${arm} (Tag ${day}/${days})`,
};

interface TgWebApp {
  initData?: string;
  themeParams?: Record<string, string | undefined>;
  ready?: () => void;
  expand?: () => void;
  close?: () => void;
}
declare global {
  interface Window { Telegram?: { WebApp?: TgWebApp } }
}

type Status = 'loading' | 'ready' | 'saving' | 'saved' | 'unauthorized' | 'error';

function localToday(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function themeStyle(tp?: Record<string, string | undefined>): React.CSSProperties {
  const s: Record<string, string> = {};
  if (tp?.bg_color) s['--ck-bg'] = tp.bg_color;
  if (tp?.text_color) s['--ck-text'] = tp.text_color;
  if (tp?.hint_color) s['--ck-hint'] = tp.hint_color;
  if (tp?.secondary_bg_color) s['--ck-card'] = tp.secondary_bg_color;
  if (tp?.button_color) s['--ck-accent'] = tp.button_color;
  if (tp?.button_text_color) s['--ck-accent-text'] = tp.button_text_color;
  return s as React.CSSProperties;
}

function CheckinInner() {
  const params = useSearchParams();
  const dateParam = params.get('date');
  const [tg, setTg] = useState<TgWebApp | null>(null);
  const [status, setStatus] = useState<Status>('loading');
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [form, setForm] = useState<FormRow[]>([]);
  const [theme, setTheme] = useState<React.CSSProperties>({});
  const [tgChecked, setTgChecked] = useState(false);
  const reqId = useRef(0);
  const touched = useRef(false);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const initTelegram = useCallback(() => {
    const wa = window.Telegram?.WebApp;
    if (!wa) return;
    setTgChecked(true);
    // The script also defines WebApp in a plain browser (empty initData):
    // only a real Mini App launch gets the Telegram path (close() after save).
    if (!isInsideTelegram(wa)) return;
    wa.ready?.();
    wa.expand?.();
    setTg(wa);
    setTheme(themeStyle(wa.themeParams));
  }, []);

  // Script may already be loaded (client navigation / cached).
  useEffect(() => { initTelegram(); }, [initTelegram]);

  const initData = tg?.initData || '';

  const load = useCallback(async () => {
    const id = ++reqId.current;
    setStatus('loading');
    try {
      const url = apiUrl(dateParam ? `/api/checkin?date=${encodeURIComponent(dateParam)}` : '/api/checkin');
      const res = await fetch(url, {
        headers: initData ? { 'X-Telegram-Init-Data': initData } : {},
        cache: 'no-store',
      });
      if (id !== reqId.current) return;
      if (res.status === 401) { setStatus('unauthorized'); return; }
      if (!res.ok) { setStatus('error'); return; }
      const p = (await res.json()) as Proposal;
      if (id !== reqId.current) return;
      setProposal(p);
      // never overwrite edits the user already made
      if (!touched.current) setForm(proposalToForm(p));
      setStatus('ready');
    } catch {
      if (id === reqId.current) setStatus('error');
    }
  }, [dateParam, initData]);

  // Give the Telegram script up to 1.5 s to load so initData is in the first
  // request; outside Telegram (or if it never loads) go ahead without it.
  useEffect(() => {
    const t = setTimeout(() => setTgChecked(true), 1500);
    return () => clearTimeout(t);
  }, []);
  useEffect(() => {
    if (tgChecked) load();
  }, [tgChecked, load]);
  useEffect(() => () => { if (closeTimer.current) clearTimeout(closeTimer.current); }, []);
  // Outside Telegram the form must not stay locked after a failed/slow save.
  useEffect(() => {
    if (status !== 'saved' || tg?.close) return;
    const t = setTimeout(() => setStatus('ready'), 2000);
    return () => clearTimeout(t);
  }, [status, tg]);

  const save = async () => {
    if (!proposal) return;
    setStatus('saving');
    try {
      const res = await fetch(apiUrl('/api/checkin'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(initData ? { 'X-Telegram-Init-Data': initData } : {}),
        },
        body: JSON.stringify({ date: proposal.date, answers: formToAnswers(form), initData }),
      });
      if (res.status === 401) { setStatus('unauthorized'); return; }
      if (!res.ok) { setStatus('error'); return; }
      setStatus('saved');
      if (tg?.close) closeTimer.current = setTimeout(() => tg.close?.(), 800);
    } catch {
      setStatus('error');
    }
  };

  const update = (id: number, patch: Partial<FormRow>) =>
    { touched.current = true; setForm((f) => f.map((r) => (r.item_id === id ? { ...r, ...patch } : r))); };

  const hasDose = (r: FormRow) => r.dose !== null || r.unit !== null;
  const busy = status === 'saving' || (status === 'saved' && !!tg?.close);

  return (
    <div
      className="fixed inset-0 overflow-y-auto"
      style={{
        '--ck-bg': '#0a0a0f', '--ck-text': '#f0f0f5', '--ck-hint': 'rgba(240,240,245,0.55)',
        '--ck-card': 'rgba(255,255,255,0.05)', '--ck-accent': '#818cf8', '--ck-accent-text': '#0a0a0f',
        background: 'var(--ck-bg)', color: 'var(--ck-text)', ...theme,
      } as React.CSSProperties}
    >
      <Script src="https://telegram.org/js/telegram-web-app.js" strategy="afterInteractive" onLoad={initTelegram} />
      <div className="mx-auto w-full max-w-[480px] px-4 py-5 pb-8">
        {status === 'loading' && <p style={{ color: 'var(--ck-hint)' }}>{T.loading}</p>}

        {status === 'unauthorized' && (
          <p role="alert" className="rounded-xl p-4" style={{ background: 'var(--ck-card)', color: '#f87171' }}>{T.unauthorized}</p>
        )}

        {status === 'error' && !proposal && (
          <div role="alert" className="rounded-xl p-4 space-y-3" style={{ background: 'var(--ck-card)' }}>
            <p style={{ color: '#f87171' }}>{T.failed}</p>
            <button onClick={load} className="min-h-[44px] w-full rounded-xl font-semibold"
              style={{ background: 'var(--ck-accent)', color: 'var(--ck-accent-text)' }}>{T.retry}</button>
          </div>
        )}

        {proposal && status !== 'unauthorized' && (
          <>
            <h1 className="text-xl font-semibold mb-1">{headerText(proposal.date, localToday())}</h1>
            {proposal.already_answered && form.some((_, i) => proposal.items[i]?.from_answer) && (
              <p className="text-sm mb-3" style={{ color: 'var(--ck-hint)' }}>{T.already}</p>
            )}
            {proposal.tonight.length > 0 && (
              <ul className="mb-3 space-y-1 text-sm" style={{ color: 'var(--ck-hint)' }}>
                {proposal.tonight.map((t) => (
                  <li key={`${t.experiment_id}-${t.item_id}`}>
                    {T.tonight(t.label, t.arm === 'off' ? T.armOff : t.arm === 'on' ? T.armOn : t.arm.toUpperCase(), t.day, t.days)}
                  </li>
                ))}
              </ul>
            )}

            {form.length === 0 && <p style={{ color: 'var(--ck-hint)' }}>{T.noItems}</p>}

            <ul className="space-y-2">
              {form.map((r) => (
                <li key={r.item_id} className="rounded-2xl p-3 flex items-center gap-3" style={{ background: 'var(--ck-card)' }}>
                  <button
                    role="switch" aria-checked={r.done} aria-label={r.label}
                    onClick={() => update(r.item_id, { done: !r.done })}
                    disabled={busy}
                    className="relative shrink-0 h-[44px] w-[64px] rounded-full transition-colors"
                    style={{ background: r.done ? 'var(--ck-accent)' : 'rgba(128,128,128,0.35)' }}
                  >
                    <span className="absolute top-[6px] h-[32px] w-[32px] rounded-full bg-white transition-all"
                      style={{ left: r.done ? 28 : 4 }} />
                  </button>
                  <div className="flex-1 min-w-0">
                    <div className="font-medium truncate">{r.label}</div>
                    <div className="flex gap-1 mt-0.5">
                      {r.unsure && (
                        <span className="text-xs rounded px-1.5" style={{ background: 'rgba(251,191,36,0.2)', color: '#fbbf24' }} title={T.unsure} aria-label={T.unsure}>?</span>
                      )}
                      {r.from_experiment && (
                        <span className="text-xs rounded px-1.5" style={{ background: 'rgba(129,140,248,0.2)', color: 'var(--ck-accent)' }}>{T.experiment}</span>
                      )}
                    </div>
                  </div>
                  {hasDose(r) && (
                    <div className="flex items-center shrink-0">
                      <button aria-label={T.doseLess} disabled={busy}
                        onClick={() => update(r.item_id, { dose: stepDose(r.dose, r.unit, -1) })}
                        className="h-[44px] w-[44px] text-xl rounded-xl disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ck-accent)]" style={{ background: 'rgba(128,128,128,0.2)' }}>−</button>
                      <span className="min-w-[56px] text-center tabular-nums text-sm">
                        {r.dose ?? 0}{r.unit ? ` ${r.unit}` : ''}
                      </span>
                      <button aria-label={T.doseMore} disabled={busy}
                        onClick={() => update(r.item_id, { dose: stepDose(r.dose, r.unit, 1) })}
                        className="h-[44px] w-[44px] text-xl rounded-xl disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ck-accent)]" style={{ background: 'rgba(128,128,128,0.2)' }}>+</button>
                    </div>
                  )}
                </li>
              ))}
            </ul>

            {status === 'error' && (
              <p role="alert" className="mt-3 text-sm" style={{ color: '#f87171' }}>{T.failed}</p>
            )}

            <button onClick={save} disabled={busy}
              className="mt-4 w-full min-h-[52px] rounded-2xl text-base font-semibold disabled:opacity-70"
              style={{ background: status === 'saved' ? '#34d399' : 'var(--ck-accent)', color: 'var(--ck-accent-text)' }}>
              {status === 'saved' ? T.saved : status === 'saving' ? T.saving : T.save}
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export default function CheckinPage() {
  return (
    <Suspense fallback={null}>
      <CheckinInner />
    </Suspense>
  );
}
