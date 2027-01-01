/**
 * Admin → AI system → Speech recognition (GET/PUT /api/voice/stt-settings, site admins only):
 * which engine turns recordings into text (auto: tinyasr on the CPU first, Whisper on the GPU as
 * the fallback), tinyasr's threads and beam, the Whisper retry when tinyasr hears nothing, and how
 * sure Laya must be before a tinyasr word goes to Krikri. Also shows what the speech service has.
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Checkbox, Panel, Select, useToast } from '../../design';
import { apiFetch, errorText, getCurrentToken } from '../../app/http';
import { t } from '../../i18n';

const yesNo = (v) => (v == null ? '—' : v ? t('voice:yes', 'Yes') : t('voice:no', 'No'));
const range = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => a + i);
const FLAGS = [0.7, 0.75, 0.8, 0.85, 0.9, 0.95];

export default function SttEnginePanel() {
  const { toast } = useToast();
  const [s, setS] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const take = (d) => {
    setS(d);
    setForm({ engine: d.engine, threads: d.threads, beam: d.beam, retry_empty: d.retry_empty, tinyasr_flag: d.tinyasr_flag });
  };
  const load = useCallback(() => {
    apiFetch(getCurrentToken(), '/voice/stt-settings').then((r) => {
      if (r.ok && r.data && r.data.engine) { take(r.data); setFailed(false); } else setFailed(true);
    });
  }, []);
  useEffect(() => { load(); }, [load]);
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    const r = await apiFetch(getCurrentToken(), '/voice/stt-settings', { method: 'PUT', body: form });
    setBusy(false);
    if (r.ok && r.data && r.data.engine) {
      take(r.data);
      toast({ tone: 'ok', title: t('voice:saved', 'Voice settings saved.') });
    } else toast({ tone: 'danger', title: errorText(r.data, t('voice:saveFailed', 'Could not save the voice settings')) });
  };
  const ta = (s && s.tinyasr) || null;
  const langs = (ta && ta.langs) || [];
  const counts = (s && s.counts) || null;
  const noWhisper = !!s && s.speech_up && s.whisper_installed === false;
  const noTiny = s && s.speech_up && form && form.engine !== 'whisper' && !(ta && ta.binary && langs.length);
  return (
    <Panel title={t('voice:sttEngine.adminTitle', 'Speech recognition')} className="sr-admin__panel" data-testid="stt-engine-admin">
      {failed ? <p className="sr-admin__warn">{t('voice:sttEngine.loadFailed', 'Could not read the speech recognition settings.')}</p> : null}
      {s && form ? (
        <form className="sr-form" onSubmit={save}>
          <Select
            label={t('voice:sttEngine.engine', 'Engine')}
            value={form.engine}
            onChange={(e) => set('engine', e.target.value)}
            options={[
              { value: 'auto', label: t('voice:sttEngine.auto', 'Auto: tinyasr first, Whisper as fallback') },
              { value: 'tinyasr', label: t('voice:sttEngine.tinyasr', 'tinyasr only (CPU)') },
              { value: 'whisper', label: t('voice:sttEngine.whisper', 'Whisper only (GPU)'), disabled: noWhisper && form.engine !== 'whisper' },
            ]}
          />
          {form.engine !== 'whisper' ? (
            <>
              <Select
                label={t('voice:sttEngine.threads', 'tinyasr CPU threads')}
                value={String(form.threads)}
                onChange={(e) => set('threads', Number(e.target.value))}
                options={range(1, 8).map((n) => ({ value: String(n), label: String(n) }))}
              />
              <Select
                label={t('voice:sttEngine.beam', 'tinyasr beam (1 = fastest, 4 = default)')}
                value={String(form.beam)}
                onChange={(e) => set('beam', Number(e.target.value))}
                options={range(1, 8).map((n) => ({ value: String(n), label: String(n) }))}
              />
              <Select
                label={t('voice:sttEngine.flag', 'Laya threshold for tinyasr words')}
                value={String(form.tinyasr_flag)}
                onChange={(e) => set('tinyasr_flag', Number(e.target.value))}
                options={FLAGS.map((n) => ({ value: String(n), label: n.toFixed(2) }))}
              />
            </>
          ) : null}
          {form.engine === 'auto' && !noWhisper ? (
            <Checkbox
              label={t('voice:sttEngine.retryEmpty', 'Ask Whisper again when tinyasr hears nothing')}
              checked={!!form.retry_empty}
              onChange={(e) => set('retry_empty', e.target.checked)}
            />
          ) : null}
          <div className="sr-admin__kv">
            <div><strong>{t('voice:sttEngine.tinyBinary', 'tinyasr program installed:')}</strong> {s.speech_up ? yesNo(ta && ta.binary) : '—'}</div>
            <div><strong>{t('voice:sttEngine.tinyModels', 'tinyasr languages:')}</strong> {s.speech_up ? (langs.length ? langs.join(', ') : t('voice:sttEngine.none', 'none')) : '—'}</div>
            <div><strong>{t('voice:sttEngine.detector', 'Language detector installed:')}</strong> {s.speech_up ? yesNo(ta && ta.detector) : '—'}</div>
            <div><strong>{t('voice:sttEngine.whisperInstalled', 'Whisper installed (optional):')}</strong> {s.speech_up ? yesNo(s.whisper_installed) : '—'}</div>
            <div><strong>{t('voice:sttEngine.whisperLoaded', 'Whisper loaded on the GPU:')}</strong> {s.speech_up ? yesNo(s.whisper_loaded) : '—'}</div>
            <div><strong>{t('voice:sttEngine.vram', 'GPU memory free / Whisper needs:')}</strong> {s.vram_free_mb == null ? '—' : `${s.vram_free_mb} / ${s.vram_needed_mb} MB`}</div>
            {counts ? (
              <div data-testid="stt-counts"><strong>{t('voice:sttEngine.counts', 'Since the speech service started:')}</strong>{' '}
                {t('voice:sttEngine.countsLine', 'tinyasr {{tinyasr}}, Whisper {{whisper}}, fallbacks {{fallback}}, failed {{failed}}, language corrected {{switched}}', { switched: 0, ...counts })}
              </div>
            ) : null}
          </div>
          {!s.speech_up ? <p className="sr-admin__warn">{t('voice:sttEngine.noSpeech', 'The speech service is not reachable, so its state cannot be shown.')}</p> : null}
          {noWhisper && form.engine !== 'whisper' ? <p className="sr-muted sr-small">{t('voice:sttEngine.addWhisper', 'To add Whisper (NVIDIA GPU, about 3 GB), run native/build.sh --whisper on the server and restart; on Docker, use docker-compose.whisper.yml. See docs/VOICE.md.')}</p> : null}
          {noWhisper && form.engine === 'whisper' ? <p className="sr-admin__warn">{t('voice:sttEngine.noWhisperOnly', 'Whisper is not installed in the speech service: with “Whisper only” every recording will fail. Pick Auto.')}</p> : null}
          {noTiny && !noWhisper && form.engine === 'auto' ? <p className="sr-admin__warn">{t('voice:sttEngine.noTiny', 'tinyasr is not installed in the speech service: recordings use Whisper.')}</p> : null}
          {noTiny && noWhisper && form.engine === 'auto' ? <p className="sr-admin__warn">{t('voice:sttEngine.noEngine', 'Neither tinyasr nor Whisper is installed in the speech service: every recording will fail.')}</p> : null}
          {noTiny && form.engine === 'tinyasr' ? <p className="sr-admin__warn">{t('voice:sttEngine.noTinyOnly', 'tinyasr is not installed in the speech service: with “tinyasr only” every recording will fail. Pick Auto or Whisper.')}</p> : null}
          <p className="sr-muted sr-small">{t('voice:sttEngine.explainAuto', 'tinyasr runs on the CPU, so it works while the chat model fills the GPU. In our tests it beat Whisper in Greek, and Whisper was better in English, most of all with noise. Whisper needs about 2 GB of free GPU memory; Auto uses it only when tinyasr is missing, fails or hears nothing.')}</p>
          <p className="sr-muted sr-small">{t('voice:sttEngine.explainFlag', 'tinyasr gives no confidence per word, so Laya checks its words without one; a higher threshold sends fewer of them to Krikri for a fix.')}</p>
          <div className="sr-form__actions">
            <Button type="submit" variant="primary" loading={busy}>{t('common:save', 'Save')}</Button>
          </div>
        </form>
      ) : null}
    </Panel>
  );
}
