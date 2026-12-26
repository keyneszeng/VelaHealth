import { Button, Text, View } from '@tarojs/components';
import type { ConsentType } from '../types/contracts';
import { request } from '../services/api';

interface ConsentModalProps {
  visible: boolean;
  consentType: ConsentType;
  title: string;
  purpose: string;
  impact: string;
  onGranted: () => void;
  onDeclined: () => void;
}

/**
 * 敏感信息单独同意独立弹窗（不捆绑总协议，覆盖率 100%，PIA 留痕）。
 */
export function ConsentModal({
  visible,
  consentType,
  title,
  purpose,
  impact,
  onGranted,
  onDeclined,
}: ConsentModalProps) {
  if (!visible) return null;

  const promptText = `${title}|${purpose}|${impact}`;

  const handleGrant = async () => {
    await request('/api/consents', 'POST', {
      consent_type: consentType,
      doc_version: 'v1.2',
      prompt_text: promptText,
      action: 'GRANT',
    });
    onGranted();
  };

  return (
    <View style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.55)', padding: '24px', zIndex: 999 }}>
      <View style={{ background: '#ffffff', borderRadius: '12px', padding: '20px', marginTop: '120px' }}>
        <Text style={{ fontSize: '16px', fontWeight: 700, color: '#0f172a', display: 'block' }}>{title}</Text>
        <Text style={{ fontSize: '13px', color: '#334155', display: 'block', marginTop: '10px' }}>
          必要性说明：{purpose}
        </Text>
        <Text style={{ fontSize: '13px', color: '#475569', display: 'block', marginTop: '6px' }}>
          拒绝影响：{impact}
        </Text>
        <View style={{ display: 'flex', gap: '10px', marginTop: '16px' }}>
          <Button onClick={onDeclined} style={{ flex: 1 }}>暂不同意</Button>
          <Button onClick={handleGrant} type="primary" style={{ flex: 1 }}>单独同意</Button>
        </View>
      </View>
    </View>
  );
}
