import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

interface ConsentStateItem {
  consent_type: string;
  action: 'GRANT' | 'REVOKE';
  doc_version: string;
  created_at: string;
}

/**
 * 5.2 隐私与授权中心：单独同意管理、撤回、数据导出与账号注销。
 */
export default function ConsentPage() {
  const [consents, setConsents] = useState<ConsentStateItem[]>([]);

  const load = async () => {
    const res = await request<{ items: ConsentStateItem[] }>('/api/consents');
    setConsents(res.items);
  };

  useEffect(() => {
    void load();
  }, []);

  const revoke = async (consentType: string) => {
    await request('/api/consents', 'POST', {
      consent_type: consentType,
      doc_version: 'v1.2',
      prompt_text: `撤回授权:${consentType}`,
      action: 'REVOKE',
    });
    Taro.showToast({ title: '已撤回该项授权', icon: 'none' });
    void load();
  };

  const exportData = async () => {
    const res = await request<{ indicator_count: number; consent_count: number }>('/api/account/export', 'POST');
    Taro.showToast({ title: `已导出 ${res.indicator_count} 条指标与 ${res.consent_count} 条留痕`, icon: 'none' });
  };

  const deleteAccount = async () => {
    await request('/api/account/delete', 'POST');
    Taro.removeStorageSync('auth_token');
    Taro.reLaunch({ url: '/pages/login/index' });
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '10px' }}>
        敏感信息单独授权管理
      </Text>
      {consents.map((c) => (
        <View
          key={c.consent_type}
          style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '10px 0', borderBottom: '1px solid #e2e8f0' }}
        >
          <View>
            <Text style={{ fontSize: '13px', fontWeight: 600, display: 'block' }}>{c.consent_type}</Text>
            <Text style={{ fontSize: '11px', color: '#64748b' }}>状态：{c.action}（{c.doc_version}）</Text>
          </View>
          {c.action === 'GRANT' ? (
            <Button size="mini" onClick={() => revoke(c.consent_type)}>撤回</Button>
          ) : null}
        </View>
      ))}
      <View style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '20px' }}>
        <Button onClick={exportData}>导出本人数据快照</Button>
        <Button onClick={deleteAccount}>注销账号</Button>
      </View>
    </View>
  );
}
