import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { EmptyState } from '../../components/EmptyState';
import { THEME, cardStyle, primaryBtnStyle } from '../../styles/theme';
import type { FormalIndicatorRecord } from '../../types/contracts';

/**
 * 5.2 个人健康档案：仅展示已确认入库的客观指标，无数据不渲染假数据。
 */
export default function ArchivePage() {
  const [items, setItems] = useState<FormalIndicatorRecord[]>([]);

  useEffect(() => {
    void request<{ items: FormalIndicatorRecord[] }>('/api/archive/indicators').then((res) => {
      setItems(res.items);
    });
  }, []);

  return (
    <View style={{ minHeight: '100vh', background: THEME.canvas, padding: '16px' }}>
      <View style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '14px' }}>
        <View>
          <Text style={{ fontSize: '22px', fontWeight: 700, color: THEME.ink, display: 'block' }}>健康档案</Text>
          <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '2px' }}>仅展示经您本人确认入库的客观指标</Text>
        </View>
        <Button size="mini" style={{ background: THEME.surface, color: THEME.secondary, borderRadius: THEME.radiusPill, border: `1px solid ${THEME.border}`, margin: 0 }} onClick={() => Taro.navigateTo({ url: '/pages/consent/index' })}>
          隐私授权
        </Button>
      </View>

      <Button style={{ ...primaryBtnStyle, width: '100%', padding: '10px 0', marginBottom: '16px', boxShadow: THEME.shadowCard }} onClick={() => Taro.navigateTo({ url: '/pages/report/index' })}>
        拍照 / 上传报告提取指标
      </Button>

      {items.length === 0 ? (
        <EmptyState
          message="暂无已确认的健康指标记录"
          actionLabel="上传检查报告"
          onAction={() => Taro.navigateTo({ url: '/pages/report/index' })}
        />
      ) : (
        items.map((r) => {
          const isNormal = r.abnormal_flag === 'NORMAL';
          return (
            <View key={r.id} style={{ ...cardStyle, marginBottom: '12px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <View>
                <Text style={{ fontSize: '14px', fontWeight: 600, color: THEME.ink, display: 'block' }}>{r.indicator_code}</Text>
                <Text style={{ fontSize: '11px', color: THEME.muted, display: 'block', marginTop: '4px' }}>
                  来源：{r.source_channel === 'REPORT_CONFIRMED' ? '报告确认入库' : '本人自测录入'}
                </Text>
              </View>
              <View style={{ textAlign: 'right' }}>
                <Text style={{ fontSize: '20px', fontWeight: 700, color: THEME.ink, display: 'block' }}>
                  {r.value} <Text style={{ fontSize: '12px', color: THEME.muted, fontWeight: 500 }}>{r.unit}</Text>
                </Text>
                <View style={{ display: 'inline-block', marginTop: '4px', padding: '2px 8px', borderRadius: THEME.radiusPill, background: isNormal ? THEME.successSoft : THEME.warningSoft }}>
                  <Text style={{ fontSize: '11px', fontWeight: 600, color: isNormal ? THEME.success : THEME.warning }}>
                    {isNormal ? '参考范围内' : r.abnormal_flag === 'HIGH' ? '偏高（字典标记）' : '偏低（字典标记）'}
                  </Text>
                </View>
              </View>
            </View>
          );
        })
      )}
    </View>
  );
}
