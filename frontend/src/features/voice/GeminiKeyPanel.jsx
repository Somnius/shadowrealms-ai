/**
 * Profile → Your own Gemini key (/voice/gemini-key): lines this player listens to are spoken by
 * Gemini on their key, before the site's key unless the admin overrides that. The key is write-only: the server only
 * says whether one is set and its last four characters.
 */
import { useEffect, useState } from 'react';
import { Button, Input, Panel, useToast } from '../../design';
import { useApi } from '../../app/AuthContext';
import { errorText } from '../../app/http';
import { getLanguage, t } from '../../i18n';
import { previewVoice } from './serverVoice';

export const KEY_PAGE = 'https://aistudio.google.com/apikey';

export default function GeminiKeyPanel() {
  const api = useApi();
  const { toast } = useToast();
  const [status, setStatus] = useState(null);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState('');
  useEffect(() => {
    let live = true;
    api('/voice/gemini-key').then((r) => {
      if (live && r.ok && r.data) setStatus(r.data);
    });
    return () => {
      live = false;
    };
  }, [api]);
  if (!status) return null;

  const save = async (e) => {
    e.preventDefault();
    setBusy('save');
    const r = await api('/voice/gemini-key', { method: 'PUT', body: { key: draft.trim() } });
    setBusy('');
    if (!r.ok) {
      const refused = r.data && r.data.code === 'GEMINI_KEY_REFUSED';
      toast({ tone: 'danger', title: refused ? t('voice:ownKey.refused', 'Google did not accept this key, so it was not saved.') : errorText(r.data, t('voice:ownKey.failed', 'Could not save the key')) });
      return;
    }
    setStatus(r.data);
    setDraft('');
    toast(r.data.checked
      ? { tone: 'ok', title: t('voice:ownKey.saved', 'Key saved. Google accepted it.') }
      : { tone: 'warn', title: t('voice:ownKey.savedUnchecked', 'Key saved, but Google could not be asked whether it works.') });
  };
  const remove = async () => {
    setBusy('remove');
    const r = await api('/voice/gemini-key', { method: 'DELETE' });
    setBusy('');
    if (!r.ok) toast({ tone: 'danger', title: errorText(r.data, t('voice:ownKey.removeFailed', 'Could not remove the key')) });
    else {
      setStatus(r.data);
      toast({ tone: 'ok', title: t('voice:ownKey.removed', 'Key removed.') });
    }
  };
  const hear = async () => {
    setBusy('hear');
    try {
      const job = await previewVoice(api, 'gemini-Kore', getLanguage() === 'el' ? 'el' : 'en', { ownKey: true });
      if (job.cloud_error) toast({ tone: 'warn', title: t('voice:ownKey.hearLocal', 'Gemini did not answer on your key, so this is the local voice.') });
    } catch {
      toast({ tone: 'warn', title: t('voice:previewFailed', 'Could not play the sample. Try again in a moment.') });
    }
    setBusy('');
  };

  return (
    <Panel title={t('voice:ownKey.title', 'Your own Gemini key')} icon="ear" data-testid="own-gemini-key">
      <form className="sr-form" onSubmit={save}>
        <p className="sr-muted">
          {t('voice:ownKey.body', 'We suggest adding a Google Gemini API key of your own. The lines you listen to are then spoken by Gemini’s voices on your key, in every chronicle. Only you hear them, and use counts on your Google account.')}
        </p>
        <p>{status.set ? t('voice:ownKey.set', 'Key saved: {{masked}}', { masked: status.masked }) : t('voice:ownKey.none', 'No key saved.')}</p>
        {status.override ? <p className="sr-muted">{t('voice:ownKey.override', 'The site admin currently uses the site’s key first in chronicles where cloud voices are on. Your key is used in the others.')}</p> : null}
        <Input
          type="password"
          autoComplete="off"
          name="gemini-key"
          label={status.set ? t('voice:ownKey.replace', 'New key') : t('voice:ownKey.label', 'Gemini API key')}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
        <p className="sr-muted sr-small">
          <a href={KEY_PAGE} target="_blank" rel="noopener noreferrer">{t('voice:ownKey.get', 'Get a key from Google AI Studio')}</a>
        </p>
        <p className="sr-muted sr-small">
          {t('voice:ownKey.privacy', 'The text of the lines you play, and of the next few so they are ready, is sent to Google. On Google’s free tier it may be used to improve their products. The key is stored encrypted and never shown again.')}
        </p>
        <p className="sr-muted sr-small">
          {t('voice:ownKey.rules', 'Works when messages are read with server voices. A voice someone picked for the narrator or a character stays as it is, and if Gemini fails or your quota runs out, the local voices speak.')}
        </p>
        <div className="sr-form__actions">
          {status.set ? (
            <>
              <Button type="button" variant="secondary" loading={busy === 'hear'} disabled={!!busy} onClick={hear}>{t('voice:narrator.hear', 'Hear it')}</Button>
              <Button type="button" variant="secondary" loading={busy === 'remove'} disabled={!!busy} onClick={remove}>{t('voice:ownKey.remove', 'Remove key')}</Button>
            </>
          ) : null}
          <Button type="submit" variant="primary" loading={busy === 'save'} disabled={!!busy || !draft.trim()}>{t('voice:ownKey.save', 'Save key')}</Button>
        </div>
      </form>
    </Panel>
  );
}
