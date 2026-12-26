import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

/**
 * C5 分享推荐：单层服务团队归因。
 */
export default function SharePage() {
  const bindAttribution = async () => {
    await request('/api/share/attribute', 'POST', {
      referrer_id: 'coach_001',
      service_team_id: 'team_bp_01',
      content_ref: 'edu_pub_video',
    });
    Taro.showToast({ title: '已绑定专属服务团队', icon: 'none' });
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '8px' }}>推荐健康管理团队</Text>
      <Text style={{ fontSize: '12px', color: '#475569', display: 'block', marginBottom: '12px' }}>
        推荐信息仅用于为您匹配专属健康管理服务团队，不涉及任何医疗承诺。
      </Text>
      <Button type="primary" onClick={bindAttribution}>确认绑定服务团队</Button>
    </View>
  );
}
