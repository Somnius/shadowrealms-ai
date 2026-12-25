import { GothicBox } from '../GothicDecorations';
import { t } from '../../i18n';
import { buttonStyle, inputStyle, labelStyle } from './v5/forgeUi';

/**
 * In place of the forge when the server would refuse the finished sheet: the player already has a
 * locked character in another chronicle. The chronicle can still be changed (their own is allowed).
 */
export default function LockedElsewhere({ campaigns, campaignId, onCampaignChange, onCancel }) {
  return (
    <GothicBox theme="vampire" style={{ padding: '24px', maxWidth: '560px', margin: '0 auto' }}>
      <p role="alert" style={{ color: 'var(--sr-bone-100)', fontSize: '15px' }}>
        {t('profile:bring.error.locked', 'You already have a locked character in another chronicle. Only a site administrator can allow more.')}
      </p>
      <label htmlFor="locked-elsewhere-chronicle" style={labelStyle}>
        {t('wizard:field.chronicle', 'Chronicle')}
      </label>
      <select
        id="locked-elsewhere-chronicle"
        value={campaignId}
        onChange={(e) => onCampaignChange(e.target.value)}
        style={{ ...inputStyle, marginBottom: '16px' }}
      >
        {campaigns.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
      <button type="button" onClick={onCancel} style={buttonStyle}>
        {t('wizard:back', 'Back')}
      </button>
    </GothicBox>
  );
}
