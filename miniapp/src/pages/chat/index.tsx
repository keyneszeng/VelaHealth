import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Input, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { AiBadge } from '../../components/AiBadge';
import { THEME, primaryBtnStyle } from '../../styles/theme';
import type { ChatMessageItem } from '../../types/contracts';

/**
 * C4 统一会话（AI 先答 + 一键转人工健管师）：
 * AI 消息强制标「AI生成」；人工接入/排队后 AI 彻底禁言。
 */
export default function ChatPage() {
  const [sessionId, setSessionId] = useState('');
  const [state, setState] = useState('AI_ACTIVE');
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);

  const ensureSession = async (): Promise<string> => {
    if (sessionId) return sessionId;
    const res = await request<{ session_id: string; state: string }>('/api/chat/sessions', 'POST');
    setSessionId(res.session_id);
    setState(res.state);
    return res.session_id;
  };

  const sendMessage = async () => {
    if (!input.trim()) return;
    const sid = await ensureSession();
    const userMsg: ChatMessageItem = { id: String(Date.now()), sender_role: 'USER', source_type: 'HUMAN', content: input };
    setMessages((prev) => [...prev, userMsg]);
    const content = input;
    setInput('');
    const res = await request<{ state: string; reply?: string; source_type?: 'AI' | 'SYSTEM'; ai_replied: boolean }>(
      `/api/chat/sessions/${sid}/message`,
      'POST',
      { content }
    );
    setState(res.state);
    if (res.reply) {
      setMessages((prev) => [
        ...prev,
        { id: `r_${Date.now()}`, sender_role: res.source_type === 'AI' ? 'AI' : 'SYSTEM', source_type: res.source_type || 'SYSTEM', content: res.reply! },
      ]);
    }
  };

  const handoff = async () => {
    const sid = await ensureSession();
    const res = await request<{ state: string }>(`/api/chat/sessions/${sid}/handoff`, 'POST');
    setState(res.state);
    Taro.showToast({ title: '已转接人工健管师，AI 已静默', icon: 'none' });
  };

  const stateLabel = state === 'AI_ACTIVE' ? 'AI 助手在线' : state === 'QUEUING' ? '排队转接健管师' : state === 'HUMAN_ACTIVE' ? '健管师接待中' : '会话已结束';

  return (
    <View style={{ minHeight: '100vh', background: THEME.canvas, display: 'flex', flexDirection: 'column', padding: '12px 16px 20px' }}>
      <View style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: THEME.surface, padding: '10px 14px', borderRadius: THEME.radiusLg, border: `1px solid ${THEME.borderSoft}`, marginBottom: '12px', boxShadow: THEME.shadowCard }}>
        <View style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <View style={{ width: '8px', height: '8px', borderRadius: THEME.radiusPill, background: state === 'AI_ACTIVE' ? THEME.ai : state === 'QUEUING' ? THEME.warning : THEME.success }} />
          <Text style={{ fontSize: '13px', fontWeight: 600, color: THEME.ink }}>{stateLabel}</Text>
        </View>
        <Button size="mini" style={{ background: THEME.primarySoft, color: THEME.primaryDark, borderRadius: THEME.radiusPill, border: `1px solid ${THEME.primaryBorder}`, margin: 0, fontWeight: 600 }} onClick={handoff}>
          向健管师咨询
        </Button>
      </View>

      <View style={{ flex: 1, minHeight: '320px', display: 'flex', flexDirection: 'column', gap: '10px', marginBottom: '14px' }}>
        {messages.length === 0 ? (
          <View style={{ textAlign: 'center', padding: '48px 20px' }}>
            <Text style={{ fontSize: '14px', color: THEME.secondary, fontWeight: 600, display: 'block' }}>您好，我是您的健康管理助手</Text>
            <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '6px' }}>支持日常饮食、运动与指标科普；不提供诊断或处方建议</Text>
          </View>
        ) : messages.map((m) => {
          const isUser = m.sender_role === 'USER';
          return (
            <View
              key={m.id}
              style={{
                maxWidth: '84%',
                alignSelf: isUser ? 'flex-end' : 'flex-start',
                background: isUser ? THEME.primary : THEME.surface,
                color: isUser ? '#FFFFFF' : THEME.ink,
                padding: '11px 14px',
                borderRadius: isUser ? '16px 16px 4px 16px' : '16px 16px 16px 4px',
                border: isUser ? 'none' : `1px solid ${THEME.borderSoft}`,
                boxShadow: THEME.shadowCard,
              }}
            >
              {!isUser ? <View style={{ marginBottom: '6px' }}><AiBadge sourceType={m.source_type} /></View> : null}
              <Text style={{ fontSize: '14px', lineHeight: '1.55', display: 'block' }}>{m.content}</Text>
            </View>
          );
        })}
      </View>

      <View style={{ display: 'flex', alignItems: 'center', gap: '8px', background: THEME.surface, padding: '8px 8px 8px 14px', borderRadius: THEME.radiusPill, border: `1px solid ${THEME.border}`, boxShadow: THEME.shadowCard }}>
        <Input
          placeholder="输入健康管理问题..."
          value={input}
          onInput={(e) => setInput(e.detail.value)}
          style={{ flex: 1, fontSize: '14px', color: THEME.ink }}
        />
        <Button size="mini" style={{ ...primaryBtnStyle, padding: '0 16px', margin: 0 }} onClick={sendMessage}>发送</Button>
      </View>
    </View>
  );
}
