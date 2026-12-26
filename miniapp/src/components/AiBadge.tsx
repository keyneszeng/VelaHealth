import { Text, View } from '@tarojs/components';
import type { SourceType } from '../types/contracts';
import { THEME } from '../styles/theme';

interface AiBadgeProps {
  sourceType: SourceType;
}

/**
 * 全局强制来源标识组件：
 * AI 输出必须显式标注「AI生成」，人工健管师回复标注「健管师」。
 */
export function AiBadge({ sourceType }: AiBadgeProps) {
  if (sourceType === 'AI') {
    return (
      <View style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', background: THEME.aiSoft, padding: '2px 9px', borderRadius: THEME.radiusPill, border: '1px solid #BFDBFE' }}>
        <View style={{ width: '5px', height: '5px', borderRadius: THEME.radiusPill, background: THEME.ai }} />
        <Text style={{ fontSize: '11px', color: THEME.ai, fontWeight: 700 }}>AI生成</Text>
      </View>
    );
  }
  if (sourceType === 'HUMAN') {
    return (
      <View style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', background: THEME.successSoft, padding: '2px 9px', borderRadius: THEME.radiusPill, border: '1px solid #A7F3D0' }}>
        <View style={{ width: '5px', height: '5px', borderRadius: THEME.radiusPill, background: THEME.success }} />
        <Text style={{ fontSize: '11px', color: THEME.success, fontWeight: 700 }}>健管师</Text>
      </View>
    );
  }
  return (
    <View style={{ display: 'inline-flex', alignItems: 'center', background: '#F1F5F9', padding: '2px 9px', borderRadius: THEME.radiusPill }}>
      <Text style={{ fontSize: '11px', color: THEME.secondary, fontWeight: 600 }}>系统提示</Text>
    </View>
  );
}
