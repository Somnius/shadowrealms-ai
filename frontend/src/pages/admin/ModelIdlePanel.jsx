/**
 * Admin → AI system → Local model memory (GET/PUT /api/admin/local-model-idle): how long the local
 * chat model stays loaded after the last message. null = llama-swap's own time.
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Panel, Select, useToast } from '../../design';
import { apiFetch, errorText, getCurrentToken } from '../../app/http';
import { t } from '../../i18n';

const PATH = '/admin/local-model-idle';
const CHOICES = [1, 2, 5, 10, 15, 30, 45, 60, 120, 240];
const isState = (r) => r.ok && r.data && 'minutes' in r.data;

export default function ModelIdlePanel() {
  const { toast } = useToast();
  const [s, setS] = useState(null);
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const take = (d) => { setS(d); setValue(d.minutes == null ? '' : String(d.minutes)); };
  const load = useCallback(() => {
    apiFetch(getCurrentToken(), PATH).then((r) => {
      if (isState(r)) { take(r.data); setFailed(false); } else setFailed(true);
    });
  }, []);
  useEffect(() => { load(); }, [load]);
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    const r = await apiFetch(getCurrentToken(), PATH, { method: 'PUT', body: { minutes: value === '' ? null : Number(value) } });
    setBusy(false);
    if (isState(r)) {
      take(r.data);
      toast({ tone: 'ok', title: t('admin:modelIdle.saved', 'Saved.') });
    } else toast({ tone: 'danger', title: errorText(r.data, t('admin:modelIdle.saveFailed', 'Could not save the setting')) });
  };
  const minutes = s && s.minutes != null && !CHOICES.includes(s.minutes) ? [...CHOICES, s.minutes].sort((a, b) => a - b) : CHOICES;
  const models = (s && s.models) || [];
  return (
    <Panel title={t('admin:modelIdle.title', 'Local model memory')} className="sr-admin__panel" data-testid="model-idle-admin">
      {failed ? <p className="sr-admin__warn">{t('admin:modelIdle.loadFailed', 'Could not read this setting.')}</p> : null}
      {s && !s.gate ? (
        <p className="sr-muted sr-small">{t('admin:modelIdle.noGate', 'This works when the models run behind the local gate and llama-swap (LOCAL_GATE_SESSION, see docs/LOCAL_GATE.md). With LM Studio, set the idle time in LM Studio.')}</p>
      ) : null}
      {s && s.gate ? (
        <form className="sr-form" onSubmit={save}>
          <Select
            label={t('admin:modelIdle.label', 'Unload the model when nothing has been sent to it for')}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            options={[
              { value: '', label: t('admin:modelIdle.server', 'llama-swap’s own time (from its config)') },
              ...minutes.map((n) => ({ value: String(n), label: n === 1 ? t('admin:modelIdle.minute', '1 minute') : t('admin:modelIdle.minutes', '{{n}} minutes', { n }) })),
            ]}
          />
          {s.available ? (
            <div className="sr-admin__kv" data-testid="model-idle-loaded">
              <strong>{t('admin:modelIdle.loaded', 'Loaded now, used by this site:')}</strong>{' '}
              {models.length ? models.map((m) => t('admin:modelIdle.model', '{{id}} (last used {{min}} min ago, llama-swap’s own time {{ttl}} min)', { id: m.id, min: Math.floor(m.idle_s / 60), ttl: m.ttl_minutes })).join(', ') : t('admin:modelIdle.none', 'none')}
            </div>
          ) : <p className="sr-admin__warn">{t('admin:modelIdle.unreachable', 'The gate, llama-swap or Redis does not answer, so the setting has no effect right now.')}</p>}
          <p className="sr-muted sr-small">{t('admin:modelIdle.explain', 'A short time frees the graphics card sooner. A long time, such as 30 minutes, keeps the model ready through a session, so nobody waits for it to load after a pause. Every message starts the time again. Another model, for the other language or another program, can still take its place.')}</p>
          <div className="sr-form__actions">
            <Button type="submit" variant="primary" loading={busy}>{t('common:save', 'Save')}</Button>
          </div>
        </form>
      ) : null}
    </Panel>
  );
}
