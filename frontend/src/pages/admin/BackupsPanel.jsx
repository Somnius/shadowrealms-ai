/**
 * Admin → Backups (GET/POST /api/admin/backups, download, delete; site admins only).
 * Back up now, the list, download and delete. Restore is only done on the server with
 * scripts/sr-backup.sh (docs/BACKUPS.md), so a click here can never overwrite the data.
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Panel, useToast } from '../../design';
import { API_URL, apiFetch, errorText, getCurrentToken } from '../../app/http';
import { t } from '../../i18n';

const size = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export default function BackupsPanel() {
  const { toast } = useToast();
  const [d, setD] = useState(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(() => {
    apiFetch(getCurrentToken(), '/admin/backups').then((r) => {
      if (r.ok && r.data && Array.isArray(r.data.backups)) { setD(r.data); setFailed(false); } else setFailed(true);
    });
  }, []);
  useEffect(() => { load(); }, [load]);
  // while a backup runs, check again every 2 s
  useEffect(() => {
    if (!d || !d.status || !d.status.running) return undefined;
    const id = setTimeout(load, 2000);
    return () => clearTimeout(id);
  }, [d, load]);

  const create = async () => {
    const r = await apiFetch(getCurrentToken(), '/admin/backups', { method: 'POST' });
    if (r.ok) toast({ tone: 'ok', title: t('admin:backups.started', 'Backup started.') });
    else toast({ tone: 'danger', title: errorText(r.data, t('admin:backups.failed', 'Could not start the backup')) });
    load();
  };
  const remove = async (name) => {
    if (!window.confirm(t('admin:backups.confirmDelete', 'Delete this backup? It can’t be undone.'))) return;
    const r = await apiFetch(getCurrentToken(), `/admin/backups/${encodeURIComponent(name)}`, { method: 'DELETE' });
    if (!r.ok) toast({ tone: 'danger', title: errorText(r.data, t('admin:backups.deleteFailed', 'Could not delete the backup')) });
    load();
  };
  const download = async (name) => {
    const res = await fetch(`${API_URL}/admin/backups/${encodeURIComponent(name)}/download`, {
      headers: { Authorization: `Bearer ${getCurrentToken()}` },
    });
    if (!res.ok) { toast({ tone: 'danger', title: t('admin:backups.downloadFailed', 'Could not download the backup') }); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement('a');
    a.href = url; a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const st = (d && d.status) || {};
  return (
    <div className="sr-admin__section sr-admin__section--narrow">
      <h2 className="sr-admin__title">{t('admin:nav.backups', 'Backups')}</h2>
      <p className="sr-admin__lead">
        {t('admin:backups.lead', 'A backup holds the database, the memory store (ChromaDB), voice clips, chronicle archives and invite codes, without passwords or keys. To restore one, run scripts/sr-backup.sh restore on the server: restoring is never done from here.')}
      </p>
      <Panel title={t('admin:nav.backups', 'Backups')} className="sr-admin__panel" data-testid="backups-admin">
        {failed ? <p className="sr-admin__warn">{t('admin:backups.loadFailed', 'Could not read the backups.')}</p> : null}
        {d ? (
          <>
            <p className="sr-admin__muted">
              {d.nightly
                ? t('admin:backups.nightlyOn', 'A nightly backup runs once a day; the newest 7 are kept.').replace('7', String(d.keep || 7))
                : t('admin:backups.nightlyOff', 'No nightly backup on this install.')}
            </p>
            {d.can_create ? (
              <Button onClick={create} disabled={!!st.running} data-testid="backup-now">
                {st.running ? t('admin:backups.running', 'Backing up…') : t('admin:backups.now', 'Back up now')}
              </Button>
            ) : (
              <p className="sr-admin__muted">{t('admin:backups.scriptOnly', 'On this install, make backups on the server with scripts/sr-backup.sh create.')}</p>
            )}
            {st.error ? <p className="sr-admin__warn">{t('admin:backups.lastError', 'The last backup failed:')} {st.error}</p> : null}
            {d.backups.length === 0 ? (
              <p className="sr-admin__muted">{t('admin:backups.none', 'No backups yet.')}</p>
            ) : (
              <ul className="sr-admin__list" data-testid="backup-list">
                {d.backups.map((b) => (
                  <li key={b.name}>
                    <code>{b.name}</code> · {size(b.size)}
                    {b.nightly ? ` · ${t('admin:backups.nightly', 'nightly')}` : ''}
                    {' '}
                    {b.downloadable ? (
                      <Button variant="ghost" size="sm" onClick={() => download(b.name)}>{t('admin:backups.download', 'Download')}</Button>
                    ) : (
                      <span className="sr-admin__muted">{t('admin:backups.hasSecrets', '(contains secrets: server only)')}</span>
                    )}
                    <Button variant="ghost" size="sm" onClick={() => remove(b.name)}>{t('admin:backups.delete', 'Delete')}</Button>
                  </li>
                ))}
              </ul>
            )}
          </>
        ) : null}
      </Panel>
    </div>
  );
}
