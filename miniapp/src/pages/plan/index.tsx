import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { AiBadge } from '../../components/AiBadge';

/**
 * 5.1 计划：AI 生成草稿 → 必须用户显式确认后才生效并生成 S8 旅程。
 */
export default function PlanPage() {
  const [draft, setDraft] = useState<{ plan_id: string; status: string } | null>(null);

  const createDraft = async () => {
    const res = await request<{ plan_id: string; status: string }>('/api/plans/draft', 'POST', {
      template_code: 'HTN_STD_V1',
      scale_codes: ['PHQ-9'],
    });
    setDraft(res);
  };

  const confirmDraft = async () => {
    if (!draft) return;
    await request(`/api/plans/${draft.plan_id}/confirm`, 'POST');
    Taro.showToast({ title: '方案已生效，已生成旅程', icon: 'success' });
    Taro.switchTab({ url: '/pages/journey/index' });
  };

  return (
    <View style={{ padding: '16px' }}>
      <Button type="primary" onClick={createDraft}>生成血压管理方案草稿</Button>
      {draft ? (
        <View style={{ marginTop: '14px', padding: '12px', background: '#f8fafc', borderRadius: '8px' }}>
          <AiBadge sourceType="AI" />
          <Text style={{ display: 'block', marginTop: '8px' }}>当前状态：{draft.status}（需确认后生效）</Text>
          <Button type="primary" onClick={confirmDraft} style={{ marginTop: '10px' }}>确认方案并生效</Button>
        </View>
      ) : null}
    </View>
  );
}
