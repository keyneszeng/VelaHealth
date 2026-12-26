import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Checkbox, Input, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

interface FamilyAuthItem {
  delegate_user_id: string;
  scope_profile: boolean;
  scope_indicator: boolean;
  scope_journey: boolean;
}

/**
 * 5.2 亲情账户：家属绑定、按授权范围查看（档案/指标/计划随访可单独勾选）。
 */
export default function FamilyPage() {
  const [delegateId, setDelegateId] = useState('');
  const [scopeProfile, setScopeProfile] = useState(false);
  const [scopeIndicator, setScopeIndicator] = useState(false);
  const [scopeJourney, setScopeJourney] = useState(false);
  const [list, setList] = useState<FamilyAuthItem[]>([]);

  const load = async () => {
    const res = await request<{ items: FamilyAuthItem[] }>('/api/family/list');
    setList(res.items);
  };

  useEffect(() => {
    void load();
  }, []);

  const bind = async () => {
    if (!delegateId.trim()) return;
    await request('/api/family/bind', 'POST', {
      delegate_user_id: delegateId.trim(),
      scope_profile: scopeProfile,
      scope_indicator: scopeIndicator,
      scope_journey: scopeJourney,
    });
    setDelegateId('');
    Taro.showToast({ title: '已更新亲情授权范围', icon: 'success' });
    void load();
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '10px' }}>
        亲情账户与授权范围
      </Text>
      <Input
        placeholder="输入家属用户 ID"
        value={delegateId}
        onInput={(e) => setDelegateId(e.detail.value)}
        style={{ borderBottom: '1px solid #cbd5e1', padding: '8px 0', marginBottom: '10px' }}
      />
      <View style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '12px' }}>
        <View onClick={() => setScopeProfile((v) => !v)}>
          <Checkbox checked={scopeProfile} value="profile" /><Text> 授权查看档案</Text>
        </View>
        <View onClick={() => setScopeIndicator((v) => !v)}>
          <Checkbox checked={scopeIndicator} value="indicator" /><Text> 授权查看指标</Text>
        </View>
        <View onClick={() => setScopeJourney((v) => !v)}>
          <Checkbox checked={scopeJourney} value="journey" /><Text> 授权查看计划随访</Text>
        </View>
      </View>
      <Button type="primary" onClick={bind}>保存绑定与授权</Button>

      <View style={{ marginTop: '16px' }}>
        {list.map((item) => (
          <View key={item.delegate_user_id} style={{ padding: '10px', background: '#f8fafc', borderRadius: '8px', marginBottom: '8px' }}>
            <Text style={{ fontSize: '13px', fontWeight: 600, display: 'block' }}>{item.delegate_user_id}</Text>
            <Text style={{ fontSize: '12px', color: '#475569' }}>
              档案:{item.scope_profile ? '是' : '否'} · 指标:{item.scope_indicator ? '是' : '否'} · 计划随访:{item.scope_journey ? '是' : '否'}
            </Text>
          </View>
        ))}
      </View>
    </View>
  );
}
