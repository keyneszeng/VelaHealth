import { useEffect, useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Checkbox, Text, View } from '@tarojs/components';
import { request } from '../../services/api';
import { THEME, cardStyle, primaryBtnStyle } from '../../styles/theme';
import { AiBadge } from '../../components/AiBadge';
import type { HardwareDeviceItem, MyServiceOrderItem, ServicePackageItem } from '../../types/contracts';

const DEVICE_LABELS: Record<string, string> = {
  BP_MONITOR: '智能血压计',
  GLUCOMETER: '智能血糖仪',
  BODY_SCALE: '体脂秤',
  ECG_PATCH: '心电贴',
  SPO2_OXIMETER: '血氧仪',
  SMART_WATCH: '智能手表',
};

/**
 * C2 可编排健康管理服务包商城：
 * - 免费入组入口常驻并列
 * - 价格由服务端重算并 HMAC 签名，禁止前端传价
 * - 自动续费默认不勾选
 * - 展示运营配置的绑定硬件、关联健管师团队人工服务与 AI 大模型事务
 */
export default function MallPage() {
  const [packages, setPackages] = useState<ServicePackageItem[]>([]);
  const [orders, setOrders] = useState<MyServiceOrderItem[]>([]);
  const [devices, setDevices] = useState<HardwareDeviceItem[]>([]);
  const [autoRenew, setAutoRenew] = useState(false);

  const loadAll = async () => {
    const pkgRes = await request<{ packages: ServicePackageItem[] }>('/api/mall/packages');
    setPackages(pkgRes.packages);
    try {
      const [ordRes, devRes] = await Promise.all([
        request<{ orders: MyServiceOrderItem[] }>('/api/mall/orders'),
        request<{ devices: HardwareDeviceItem[] }>('/api/devices'),
      ]);
      setOrders(ordRes.orders);
      setDevices(devRes.devices);
    } catch {
      // 未登录时仅展示公开已上架服务包
    }
  };

  useEffect(() => {
    void loadAll();
  }, []);

  const buyPackage = async (pkgId: string) => {
    const res = await request<{ order_id: string; amount_cents: number; created_human_tasks_count?: number }>('/api/mall/orders', 'POST', {
      package_id: pkgId,
      auto_renew: autoRenew,
    });
    Taro.showToast({
      title: `下单成功 ¥${(res.amount_cents / 100).toFixed(2)}，已派发 ${res.created_human_tasks_count ?? 0} 项健管师任务`,
      icon: 'none',
    });
    await loadAll();
  };

  const runAiTask = async (orderId: string, taskCode: string) => {
    const res = await request<{ result_text: string }>(`/api/packages/${orderId}/ai-tasks/${taskCode}/run`, 'POST');
    Taro.showToast({ title: 'AI 事务执行完成', icon: 'none' });
    await loadAll();
    if (res.result_text) {
      Taro.showModal({ title: 'AI生成结果', content: res.result_text, showCancel: false });
    }
  };

  return (
    <View style={{ minHeight: '100vh', background: THEME.canvas, padding: '16px' }}>
      <View style={{ marginBottom: '14px' }}>
        <Text style={{ fontSize: '22px', fontWeight: 700, color: THEME.ink, display: 'block' }}>健康服务</Text>
        <Text style={{ fontSize: '12px', color: THEME.muted, display: 'block', marginTop: '4px' }}>硬件联动 · 健管师随访 · AI 协同事务 · 免费路径常驻</Text>
      </View>

      <View style={{ background: THEME.successSoft, border: '1px solid #A7F3D0', padding: '16px', borderRadius: THEME.radiusLg, marginBottom: '14px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <View style={{ flex: 1, paddingRight: '10px' }}>
          <Text style={{ fontSize: '14px', color: THEME.success, fontWeight: 700, display: 'block' }}>免费入组 · 常驻入口</Text>
          <Text style={{ fontSize: '12px', color: THEME.secondary, display: 'block', marginTop: '3px' }}>免费建立个人健康档案与基础管理旅程</Text>
        </View>
        <Button size="mini" style={{ background: THEME.success, color: '#FFFFFF', borderRadius: THEME.radiusPill, border: 'none', margin: 0, fontWeight: 600 }} onClick={() => Taro.switchTab({ url: '/pages/journey/index' })}>
          免费入组
        </Button>
      </View>

      {packages.map((pkg) => (
        <View key={pkg.id} style={{ ...cardStyle, marginBottom: '12px' }}>
          <View style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px' }}>
            <View style={{ flex: 1 }}>
              <Text style={{ fontSize: '16px', fontWeight: 700, color: THEME.ink, display: 'block' }}>{pkg.title}</Text>
              {pkg.description ? (
                <Text style={{ fontSize: '12px', color: THEME.secondary, display: 'block', marginTop: '4px' }}>{pkg.description}</Text>
              ) : null}
              <Text style={{ fontSize: '11px', color: THEME.muted, display: 'block', marginTop: '4px' }}>有效期 {pkg.valid_days} 天 · 服务端 HMAC 签名核价</Text>
            </View>
            <View style={{ textAlign: 'right' }}>
              <Text style={{ fontSize: '20px', fontWeight: 700, color: THEME.primaryDark }}>¥{(pkg.price_cents / 100).toFixed(2)}</Text>
            </View>
          </View>

          {(pkg.device_types?.length || pkg.human_services?.length || pkg.ai_task_rules?.length) ? (
            <View style={{ marginTop: '10px', padding: '10px', borderRadius: THEME.radiusMd, background: THEME.canvas }}>
              {pkg.device_types && pkg.device_types.length > 0 ? (
                <Text style={{ fontSize: '11px', color: THEME.secondary, display: 'block' }}>
                  联动硬件：{pkg.device_types.map((d) => DEVICE_LABELS[d] || d).join('、')}
                </Text>
              ) : null}
              {pkg.human_services && pkg.human_services.length > 0 ? (
                <Text style={{ fontSize: '11px', color: THEME.secondary, display: 'block', marginTop: '3px' }}>
                  健管师服务：{pkg.human_services.map((h) => `${h.title}（${h.freq}）`).join('、')}
                </Text>
              ) : null}
              {pkg.ai_task_rules && pkg.ai_task_rules.length > 0 ? (
                <Text style={{ fontSize: '11px', color: THEME.primaryDark, display: 'block', marginTop: '3px' }}>
                  AI 事务：{pkg.ai_task_rules.map((a) => a.title).join('、')}
                </Text>
              ) : null}
            </View>
          ) : null}

          <View style={{ marginTop: '12px', paddingTop: '10px', borderTop: `1px solid ${THEME.borderSoft}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <View onClick={() => setAutoRenew((v) => !v)} style={{ display: 'flex', alignItems: 'center' }}>
              <Checkbox checked={autoRenew} value="auto_renew" />
              <Text style={{ fontSize: '12px', color: THEME.secondary }}> 到期自动续费（默认不选）</Text>
            </View>
            <Button size="mini" style={{ ...primaryBtnStyle, margin: 0, padding: '0 18px' }} onClick={() => buyPackage(pkg.id)}>
              立即下单
            </Button>
          </View>
        </View>
      ))}

      {orders.length > 0 && (
        <View style={{ marginTop: '16px' }}>
          <Text style={{ fontSize: '15px', fontWeight: 700, color: THEME.ink, display: 'block', marginBottom: '8px' }}>
            我的已购服务与联动设备（已绑 {devices.length} 台）
          </Text>
          {orders.map((ord) => (
            <View key={ord.order_id} style={{ ...cardStyle, marginBottom: '10px' }}>
              <Text style={{ fontSize: '14px', fontWeight: 700, color: THEME.ink, display: 'block' }}>{ord.title}</Text>
              <Text style={{ fontSize: '11px', color: THEME.muted, display: 'block', marginTop: '2px' }}>服务团队：{ord.coach_team_id || '默认团队'}</Text>
              {ord.ai_task_rules && ord.ai_task_rules.length > 0 && (
                <View style={{ marginTop: '8px', display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                  {ord.ai_task_rules.map((rule) => (
                    <Button
                      key={rule.task_code}
                      size="mini"
                      style={{ background: THEME.primarySoft, color: THEME.primaryDark, borderRadius: THEME.radiusPill, border: 'none', margin: 0, fontSize: '11px' }}
                      onClick={() => runAiTask(ord.order_id, rule.task_code)}
                    >
                      执行：{rule.title}
                    </Button>
                  ))}
                </View>
              )}
              {ord.tasks && ord.tasks.slice(0, 3).map((t) => (
                <View key={t.id} style={{ marginTop: '8px', padding: '8px', borderRadius: THEME.radiusMd, background: THEME.canvas }}>
                  <View style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <AiBadge source={t.source_type} />
                    <Text style={{ fontSize: '12px', fontWeight: 600, color: THEME.ink }}>{t.title}</Text>
                  </View>
                  {t.result_text ? (
                    <Text style={{ fontSize: '11px', color: THEME.secondary, display: 'block', marginTop: '4px' }}>{t.result_text}</Text>
                  ) : (
                    <Text style={{ fontSize: '11px', color: THEME.muted, display: 'block', marginTop: '4px' }}>状态：{t.status}</Text>
                  )}
                </View>
              ))}
            </View>
          ))}
        </View>
      )}
    </View>
  );
}
