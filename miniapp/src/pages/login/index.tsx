import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Input, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

/**
 * 5.1 准入 / 5.2 登录与身份：
 * 纯 C 端手机号+验证码登录（无 web-view 注入、无 empId）。
 * 验证码 60s 冷却；连续失败 5 次锁定 30 分钟；Token 30 天。
 */
export default function LoginPage() {
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  const [countdown, setCountdown] = useState(0);

  const sendOtp = async () => {
    if (!phone || countdown > 0) return;
    try {
      const res = await request<{ cooldown_seconds: number }>('/api/auth/otp/send', 'POST', { phone });
      setCountdown(res.cooldown_seconds || 60);
      Taro.showToast({ title: '验证码已发送', icon: 'none' });
    } catch (err) {
      Taro.showToast({ title: (err as Error).message, icon: 'none' });
    }
  };

  const handleLogin = async () => {
    try {
      const res = await request<{ token: string }>('/api/auth/otp/verify', 'POST', { phone, code });
      Taro.setStorageSync('auth_token', res.token);
      Taro.switchTab({ url: '/pages/journey/index' });
    } catch (err) {
      Taro.showToast({ title: (err as Error).message, icon: 'none' });
    }
  };

  return (
    <View style={{ padding: '24px' }}>
      <Text style={{ fontSize: '20px', fontWeight: 700, display: 'block', marginBottom: '20px' }}>
        手机号登录 / 自主注册
      </Text>
      <Input
        placeholder="请输入手机号"
        type="number"
        value={phone}
        onInput={(e) => setPhone(e.detail.value)}
        style={{ borderBottom: '1px solid #cbd5e1', padding: '10px 0', marginBottom: '12px' }}
      />
      <View style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '20px' }}>
        <Input
          placeholder="请输入验证码"
          type="number"
          value={code}
          onInput={(e) => setCode(e.detail.value)}
          style={{ flex: 1, borderBottom: '1px solid #cbd5e1', padding: '10px 0' }}
        />
        <Button size="mini" disabled={countdown > 0} onClick={sendOtp}>
          {countdown > 0 ? `${countdown}s` : '获取验证码'}
        </Button>
      </View>
      <Button type="primary" onClick={handleLogin}>登录 / 注册</Button>
    </View>
  );
}
