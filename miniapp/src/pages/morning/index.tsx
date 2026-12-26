import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { EmptyState } from '../../components/EmptyState';

interface HealthIndexRes {
  has_data: boolean;
  score: number | null;
  grade: string | null;
}

/**
 * 5.2 健康晨报与指数（0-100：优秀>=80 / 良好>=60 / 一般>=40 / 需改善<40）。
 * 无数据时绝不显示假分数。
 */
export default function MorningPage() {
  const [idx, setIdx] = useState<HealthIndexRes | null>(null);

  useEffect(() => {
    void request<HealthIndexRes>('/api/health-index').then(setIdx);
  }, []);

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '18px', fontWeight: 700, display: 'block', marginBottom: '12px' }}>健康晨报与指数</Text>
      {!idx || !idx.has_data ? (
        <EmptyState
          message="数据不足，暂不生成健康指数"
          actionLabel="去记录日常数据"
          onAction={() => Taro.navigateTo({ url: '/pages/logs/index' })}
        />
      ) : (
        <View style={{ background: '#f8fafc', padding: '20px', borderRadius: '10px', textAlign: 'center' }}>
          <Text style={{ fontSize: '36px', fontWeight: 800, color: '#0369a1', display: 'block' }}>{idx.score}</Text>
          <Text style={{ fontSize: '14px', color: '#334155' }}>评级：{idx.grade}</Text>
        </View>
      )}
    </View>
  );
}
