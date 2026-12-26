import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Text, View } from '@tarojs/components';
import { request } from '../../services/api';

/**
 * 5.1 评估量表（复用 PHQ-9 / GAD-7 / ADL / MMSE，非临床风险评分）。
 */
export default function AssessmentPage() {
  const [result, setResult] = useState<{ total_score: number; non_clinical_level: string } | null>(null);

  const submitSample = async () => {
    const res = await request<{ total_score: number; non_clinical_level: string }>('/api/assessments/submit', 'POST', {
      scale_code: 'PHQ-9',
      answers: [1, 1, 2, 0, 1, 1, 0, 0, 0],
    });
    setResult(res);
    Taro.showToast({ title: '评估已完成（非临床评分）', icon: 'none' });
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '8px' }}>健康评估量表（PHQ-9）</Text>
      <Text style={{ fontSize: '12px', color: '#475569', display: 'block', marginBottom: '12px' }}>
        评估结果仅作非临床风险分层参考，不构成医疗诊断。
      </Text>
      <Button type="primary" onClick={submitSample}>提交评估</Button>
      {result ? (
        <View style={{ marginTop: '14px', padding: '12px', background: '#f8fafc', borderRadius: '8px' }}>
          <Text>总分：{result.total_score} · 非临床风险等级：{result.non_clinical_level}</Text>
        </View>
      ) : null}
    </View>
  );
}
