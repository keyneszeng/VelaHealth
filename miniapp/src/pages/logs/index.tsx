import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Input, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

const LOG_TYPES = [
  { key: 'WATER', label: '饮水', unit: 'ml', defaultVal: '200' },
  { key: 'SLEEP', label: '睡眠', unit: 'h', defaultVal: '7.5' },
  { key: 'EXERCISE', label: '运动', unit: 'min', defaultVal: '30' },
  { key: 'SYMPTOM', label: '症状', unit: '', defaultVal: '' },
  { key: 'DIET', label: '膳食', unit: '', defaultVal: '' },
] as const;

export default function LogsPage() {
  const [note, setNote] = useState('');

  const quickAdd = async (logType: string, value: string, unit: string) => {
    await request('/api/logs', 'POST', {
      log_type: logType,
      value_num: value ? Number(value) : null,
      unit: unit || null,
      note: note || null,
    });
    setNote('');
    Taro.showToast({ title: '记录已保存', icon: 'success' });
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '12px' }}>
        日常记录（饮水 / 睡眠 / 运动 / 症状 / 膳食）
      </Text>
      <Input
        placeholder="备注（可选）"
        value={note}
        onInput={(e) => setNote(e.detail.value)}
        style={{ borderBottom: '1px solid #cbd5e1', padding: '8px 0', marginBottom: '14px' }}
      />
      <View style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
        {LOG_TYPES.map((t) => (
          <Button key={t.key} onClick={() => quickAdd(t.key, t.defaultVal, t.unit)}>
            快捷记录{t.label}{t.defaultVal ? `（${t.defaultVal}${t.unit}）` : ''}
          </Button>
        ))}
      </View>
    </View>
  );
}
