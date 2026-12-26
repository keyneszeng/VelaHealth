import { Button, Text, View } from '@tarojs/components';
import { THEME, cardStyle, primaryBtnStyle } from '../styles/theme';

interface EmptyStateProps {
  message: string;
  actionLabel?: string;
  onAction?: () => void;
}

/**
 * 通用空状态组件：严格遵守“无数据不渲染假数据”。
 */
export function EmptyState({ message, actionLabel, onAction }: EmptyStateProps) {
  return (
    <View style={{ ...cardStyle, padding: '40px 20px', textAlign: 'center' }}>
      <View style={{ width: '44px', height: '44px', borderRadius: '14px', background: THEME.primarySoft, margin: '0 auto 14px', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Text style={{ fontSize: '20px', color: THEME.primary, fontWeight: 700 }}>+</Text>
      </View>
      <Text style={{ fontSize: '14px', color: THEME.secondary, display: 'block', lineHeight: '1.5' }}>{message}</Text>
      {actionLabel && onAction ? (
        <Button onClick={onAction} size="mini" style={{ ...primaryBtnStyle, marginTop: '16px', padding: '0 18px' }}>
          {actionLabel}
        </Button>
      ) : null}
    </View>
  );
}
