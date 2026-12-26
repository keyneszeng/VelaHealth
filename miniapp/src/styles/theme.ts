/**
 * 临床级宁静美学设计令牌（Clinical-Calm Design Tokens）
 * 对标 Apple Health / Oura / 丁香医生：低饱和度主色、高对比度可读性、清晰留白层级。
 */
export const THEME = {
  // 品牌主色：健康青碧
  primary: '#0D9488',
  primaryDark: '#0F766E',
  primarySoft: '#F0FDFA',
  primaryBorder: '#99F6E4',

  // 中性层级
  canvas: '#F6F7F9',
  surface: '#FFFFFF',
  surfaceSubtle: '#F8FAFC',
  border: '#E5E7EB',
  borderSoft: '#EEF2F6',

  // 文本层级
  ink: '#0F172A',
  secondary: '#475569',
  muted: '#94A3B8',

  // 语义状态
  success: '#059669',
  successSoft: '#ECFDF5',
  warning: '#D97706',
  warningSoft: '#FFFBEB',
  danger: '#E11D48',
  dangerSoft: '#FFF1F2',
  ai: '#2563EB',
  aiSoft: '#EFF6FF',

  // 圆角与阴影
  radiusLg: '18px',
  radiusMd: '12px',
  radiusPill: '999px',
  shadowCard: '0 2px 12px rgba(15, 23, 42, 0.04)',
  shadowElevated: '0 8px 24px rgba(15, 23, 42, 0.08)',
} as const;

export const cardStyle = {
  background: THEME.surface,
  borderRadius: THEME.radiusLg,
  border: `1px solid ${THEME.borderSoft}`,
  boxShadow: THEME.shadowCard,
  padding: '16px',
} as const;

export const primaryBtnStyle = {
  background: THEME.primary,
  color: '#FFFFFF',
  borderRadius: THEME.radiusPill,
  border: 'none',
  fontWeight: 600,
  fontSize: '14px',
} as const;
