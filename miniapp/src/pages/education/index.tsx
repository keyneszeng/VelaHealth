import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { EmptyState } from '../../components/EmptyState';
import type { EducationItem } from '../../types/contracts';

/**
 * C3 宣教中心：仅展示已审核发布（PUBLISHED）内容，进度回写旅程。
 */
export default function EducationPage() {
  const [items, setItems] = useState<EducationItem[]>([]);

  useEffect(() => {
    void request<{ items: EducationItem[] }>('/api/education').then((res) => setItems(res.items));
  }, []);

  const markRead = async (id: string) => {
    await request(`/api/education/${id}/progress`, 'POST', { progress_pct: 100 });
    Taro.showToast({ title: '已同步学习进度至旅程', icon: 'success' });
  };

  return (
    <View style={{ padding: '16px' }}>
      {items.length === 0 ? (
        <EmptyState message="暂无已审核宣教内容" />
      ) : (
        items.map((item) => (
          <View key={item.id} style={{ border: '1px solid #cbd5e1', borderRadius: '8px', padding: '12px', marginBottom: '10px' }}>
            <Text style={{ fontSize: '14px', fontWeight: 700, display: 'block' }}>{item.title}</Text>
            <Text style={{ fontSize: '12px', color: '#64748b', display: 'block', marginTop: '4px' }}>
              {item.media_type === 'VIDEO' ? '视频' : '图文'} · {item.category}
            </Text>
            <Button size="mini" onClick={() => markRead(item.id)} style={{ marginTop: '8px' }}>
              标记已完成学习
            </Button>
          </View>
        ))
      )}
    </View>
  );
}
