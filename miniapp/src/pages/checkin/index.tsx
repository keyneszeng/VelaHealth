import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { ConsentModal } from '../../components/ConsentModal';
import { THEME, cardStyle, primaryBtnStyle } from '../../styles/theme';

/**
 * 5.1 执行 / C6a 快捷打卡 / C6b 微信运动步数：
 * 严禁在 onLoad 自动调用 wx.getWeRunData，必须由用户主动点击触发！
 */
export default function CheckinPage() {
  const [showWerunConsent, setShowWerunConsent] = useState(false);

  const quickWater = async () => {
    await request('/api/logs', 'POST', { log_type: 'WATER', value_num: 200, unit: 'ml' });
    Taro.showToast({ title: '已记录饮水 200ml', icon: 'success' });
  };

  const medCheckin = async () => {
    const today = new Date().toISOString().slice(0, 10);
    await request('/api/medications/checkin', 'POST', {
      med_id: 'med_default',
      checkin_date: today,
      time_slot: 'MORNING',
    });
    Taro.showToast({ title: '服药打卡成功（幂等不可撤销）', icon: 'success' });
  };

  const triggerWeRunSync = async () => {
    try {
      const weRunRes = await Taro.getWeRunData();
      // 生产环境由后端换取 session_key 后 AES-128-CBC 解密近 31 天步数
      Taro.showToast({ title: `已获取密文长度 ${weRunRes.encryptedData.length}`, icon: 'none' });
    } catch {
      Taro.showToast({ title: '未授权微信运动，可在设置中开启', icon: 'none' });
    }
  };

  return (
    <View style={{ minHeight: '100vh', background: THEME.canvas, padding: '16px', display: 'flex', flexDirection: 'column', gap: '12px' }}>
      <View style={{ marginBottom: '2px' }}>
        <Text style={{ fontSize: '22px', fontWeight: 700, color: THEME.ink, display: 'block' }}>日常打卡</Text>
        <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '4px' }}>轻量记录每日服药、饮水与步数趋势</Text>
      </View>

      <View style={{ ...cardStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <View>
          <Text style={{ fontSize: '15px', fontWeight: 700, color: THEME.ink, display: 'block' }}>早晨服药打卡</Text>
          <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '3px' }}>同日同时点幂等防重，提交后不可撤销</Text>
        </View>
        <Button size="mini" style={{ ...primaryBtnStyle, margin: 0, padding: '0 16px' }} onClick={medCheckin}>打卡</Button>
      </View>

      <View style={{ ...cardStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <View>
          <Text style={{ fontSize: '15px', fontWeight: 700, color: THEME.ink, display: 'block' }}>饮水快捷记录</Text>
          <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '3px' }}>一键记录 +200 ml</Text>
        </View>
        <Button size="mini" style={{ background: THEME.primarySoft, color: THEME.primaryDark, borderRadius: THEME.radiusPill, border: `1px solid ${THEME.primaryBorder}`, margin: 0, fontWeight: 600 }} onClick={quickWater}>+200ml</Button>
      </View>

      <View style={{ ...cardStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <View style={{ flex: 1, paddingRight: '10px' }}>
          <Text style={{ fontSize: '15px', fontWeight: 700, color: THEME.ink, display: 'block' }}>同步微信运动步数</Text>
          <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '3px' }}>仅在您点击并单独授权后读取近 31 天步数</Text>
        </View>
        <Button size="mini" style={{ background: THEME.surfaceSubtle, color: THEME.ink, borderRadius: THEME.radiusPill, border: `1px solid ${THEME.border}`, margin: 0, fontWeight: 600 }} onClick={() => setShowWerunConsent(true)}>授权同步</Button>
      </View>

      <ConsentModal
        visible={showWerunConsent}
        consentType="WERUN"
        title="微信运动步数授权单独同意"
        purpose="同步您近 31 天步数趋势并纳入健康指数。"
        impact="拒绝授权不影响其他记录功能。"
        onGranted={() => { setShowWerunConsent(false); void triggerWeRunSync(); }}
        onDeclined={() => setShowWerunConsent(false)}
      />
    </View>
  );
}
