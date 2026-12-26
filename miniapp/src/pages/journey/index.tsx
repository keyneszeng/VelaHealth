import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { EmptyState } from '../../components/EmptyState';
import { THEME, cardStyle, primaryBtnStyle } from '../../styles/theme';
import type { JourneyNode } from '../../types/contracts';

/**
 * 5.2 我的健康旅程（S8 计划驱动）：
 * 替换原静态 plan/detail.tsx:309-368，按 care_plan_journey 聚合节点并直达执行。
 */
export default function JourneyPage() {
  const [nodes, setNodes] = useState<JourneyNode[]>([]);
  const [guide, setGuide] = useState<{ show: boolean; text?: string; action_route?: string }>({ show: false });

  const loadData = async () => {
    const [jRes, gRes] = await Promise.all([
      request<{ items: JourneyNode[] }>('/api/journey'),
      request<{ show: boolean; text?: string; action_route?: string }>('/api/archive/empty-guide'),
    ]);
    setNodes(jRes.items);
    setGuide(gRes);
  };

  useEffect(() => {
    void loadData();
  }, []);

  const dismissGuide = async () => {
    await request('/api/archive/empty-guide/dismiss', 'POST');
    setGuide({ show: false });
  };

  const navigateNode = (node: JourneyNode) => {
    const map: Record<JourneyNode['node_type'], string> = {
      FOLLOWUP: '/pages/chat/index',
      ASSESSMENT: '/pages/assessment/index',
      EDUCATION: '/pages/education/index',
      CHECKIN: '/pages/checkin/index',
      MEDICATION: '/pages/checkin/index',
      CONSULT: '/pages/chat/index',
    };
    void Taro.navigateTo({ url: map[node.node_type] });
  };

  const doneCount = nodes.filter((n) => n.status === 'DONE').length;

  return (
    <View style={{ minHeight: '100vh', background: THEME.canvas, padding: '16px' }}>
      <View style={{ marginBottom: '14px' }}>
        <Text style={{ fontSize: '22px', fontWeight: 700, color: THEME.ink, display: 'block' }}>我的健康旅程</Text>
        <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '4px' }}>
          {nodes.length > 0 ? `已完成 ${doneCount} / ${nodes.length} 个计划节点` : '从建档与确认方案开始'}
        </Text>
      </View>

      {/* C6c 空档案合规引导：文案禁写看病/解读结论，可忽略 */}
      {guide.show ? (
        <View style={{ background: `linear-gradient(135deg, ${THEME.primary}, ${THEME.primaryDark})`, padding: '16px', borderRadius: THEME.radiusLg, marginBottom: '14px', boxShadow: THEME.shadowElevated }}>
          <Text style={{ fontSize: '14px', fontWeight: 700, color: '#FFFFFF', display: 'block', marginBottom: '6px' }}>快速建立个人健康档案</Text>
          <Text style={{ fontSize: '13px', color: 'rgba(255,255,255,0.9)', display: 'block', lineHeight: '1.5' }}>{guide.text}</Text>
          <View style={{ display: 'flex', gap: '10px', marginTop: '12px' }}>
            <Button size="mini" style={{ background: '#FFFFFF', color: THEME.primaryDark, borderRadius: THEME.radiusPill, fontWeight: 600, margin: 0 }} onClick={() => Taro.navigateTo({ url: guide.action_route || '/pages/report/index' })}>
              去上传
            </Button>
            <Button size="mini" style={{ background: 'rgba(255,255,255,0.18)', color: '#FFFFFF', borderRadius: THEME.radiusPill, border: 'none', margin: 0 }} onClick={dismissGuide}>
              不再提示
            </Button>
          </View>
        </View>
      ) : null}

      {nodes.length === 0 ? (
        <EmptyState
          message="暂无生效的健康旅程，请先生成并确认方案"
          actionLabel="选择方案"
          onAction={() => Taro.navigateTo({ url: '/pages/plan/index' })}
        />
      ) : (
        nodes.map((node) => {
          const isAlert = node.missed_count >= 3;
          const isDone = node.status === 'DONE';
          return (
            <View
              key={node.id}
              style={{ ...cardStyle, marginBottom: '12px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '12px' }}
            >
              <View style={{ flex: 1 }}>
                <Text style={{ fontSize: '15px', fontWeight: 600, color: THEME.ink, display: 'block' }}>{node.title}</Text>
                <View style={{ display: 'flex', alignItems: 'center', gap: '6px', marginTop: '6px' }}>
                  <View style={{ padding: '2px 8px', borderRadius: THEME.radiusPill, background: isDone ? THEME.successSoft : isAlert ? THEME.dangerSoft : THEME.primarySoft }}>
                    <Text style={{ fontSize: '11px', fontWeight: 600, color: isDone ? THEME.success : isAlert ? THEME.danger : THEME.primaryDark }}>
                      {isDone ? '已完成' : isAlert ? '已触发失访预警' : '待执行'}
                    </Text>
                  </View>
                  <Text style={{ fontSize: '11px', color: THEME.muted }}>{node.node_type}</Text>
                </View>
              </View>
              <Button size="mini" style={{ ...(isDone ? { background: '#F1F5F9', color: THEME.secondary, borderRadius: THEME.radiusPill } : primaryBtnStyle), margin: 0, flexShrink: 0 }} onClick={() => navigateNode(node)}>
                {isDone ? '查看' : '执行'}
              </Button>
            </View>
          );
        })
      )}
    </View>
  );
}
