import { useState } from 'react';
import Taro from '@tarojs/taro';
import { Button, Checkbox, Text, Textarea, View } from '@tarojs/components';
import { request } from '../../services/api';
import { AiBadge } from '../../components/AiBadge';
import { ConsentModal } from '../../components/ConsentModal';
import type { IndicatorDraftItem } from '../../types/contracts';

/**
 * C1 报告指标两段流（支持拍照/相册直传本地 PaddleOCR，也支持文本粘贴）：
 * 仅提取客观指标（无诊断结论字段），必须逐条勾选确认后方可写入正式档案。
 */
export default function ReportPage() {
  const [ocrText, setOcrText] = useState('');
  const [drafts, setDrafts] = useState<IndicatorDraftItem[]>([]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [showConsent, setShowConsent] = useState(false);

  const applyDrafts = (items: IndicatorDraftItem[]) => {
    setDrafts(items);
    const initSel: Record<string, boolean> = {};
    items.forEach((d) => { initSel[d.draft_id] = false; });
    setSelected(initSel);
  };

  const uploadReportImage = async () => {
    try {
      const pick = await Taro.chooseMedia({ count: 1, mediaType: ['image'] });
      const filePath = pick.tempFiles[0].tempFilePath;
      const fs = Taro.getFileSystemManager();
      const base64 = fs.readFileSync(filePath, 'base64') as string;
      const res = await request<{ drafts: IndicatorDraftItem[] }>('/api/reports/ingest-image', 'POST', {
        object_key: `private/reports/${Date.now()}.jpg`,
        image_base64: base64,
      });
      applyDrafts(res.drafts);
    } catch (err) {
      if ((err as Error).message.startsWith('403')) {
        setShowConsent(true);
      } else {
        Taro.showToast({ title: (err as Error).message, icon: 'none' });
      }
    }
  };

  const runIngest = async () => {
    try {
      const res = await request<{ drafts: IndicatorDraftItem[] }>('/api/reports/ingest', 'POST', {
        object_key: `private/reports/${Date.now()}.jpg`,
        raw_ocr_text: ocrText,
      });
      applyDrafts(res.drafts);
    } catch (err) {
      if ((err as Error).message.startsWith('403')) {
        setShowConsent(true);
      } else {
        Taro.showToast({ title: (err as Error).message, icon: 'none' });
      }
    }
  };

  const confirmSelected = async () => {
    const draftIds = Object.keys(selected).filter((id) => selected[id]);
    if (draftIds.length === 0) {
      Taro.showToast({ title: '请至少勾选一条待确认指标', icon: 'none' });
      return;
    }
    try {
      const res = await request<{ confirmed_count: number }>('/api/reports/confirm', 'POST', {
        draft_ids: draftIds,
      });
      Taro.showToast({ title: `已确认入库 ${res.confirmed_count} 项指标`, icon: 'success' });
      setDrafts([]);
    } catch (err) {
      Taro.showToast({ title: (err as Error).message, icon: 'none' });
    }
  };

  return (
    <View style={{ padding: '16px' }}>
      <Text style={{ fontSize: '16px', fontWeight: 700, display: 'block', marginBottom: '8px' }}>
        上传检查报告提取指标（免费）
      </Text>
      <Text style={{ fontSize: '12px', color: '#475569', display: 'block', marginBottom: '12px' }}>
        仅提取客观指标用于建档，不存诊断结论、不出疾病判断。
      </Text>
      <Button type="primary" onClick={uploadReportImage} style={{ marginBottom: '10px' }}>
        拍照 / 相册上传报告图片（本地 OCR）
      </Button>
      <Textarea
        placeholder="或粘贴识别文本（例：收缩压: 145 mmHg）"
        value={ocrText}
        onInput={(e) => setOcrText(e.detail.value)}
        style={{ width: '100%', minHeight: '90px', border: '1px solid #cbd5e1', borderRadius: '6px', padding: '8px' }}
      />
      <Button onClick={runIngest} style={{ marginTop: '10px' }}>
        从文本提取指标
      </Button>

      {drafts.length > 0 ? (
        <View style={{ marginTop: '16px' }}>
          <AiBadge sourceType="AI" />
          {drafts.map((item) => (
            <View
              key={item.draft_id}
              style={{ display: 'flex', justifyContent: 'space-between', padding: '10px 0', borderBottom: '1px solid #e2e8f0' }}
              onClick={() => setSelected((prev) => ({ ...prev, [item.draft_id]: !prev[item.draft_id] }))}
            >
              <Text>{item.indicator_code}: {item.value} {item.unit}</Text>
              <Checkbox checked={!!selected[item.draft_id]} value={item.draft_id} />
            </View>
          ))}
          <Button type="primary" onClick={confirmSelected} style={{ marginTop: '12px' }}>
            确认勾选指标入档
          </Button>
        </View>
      ) : null}

      <ConsentModal
        visible={showConsent}
        consentType="REPORT_UPLOAD"
        title="报告上传与指标提取单独同意"
        purpose="仅用于识别您主动上传报告中的客观指标并生成待确认草稿。"
        impact="拒绝后无法自动提取报告指标，但仍可手动录入自测数值。"
        onGranted={() => { setShowConsent(false); void uploadReportImage(); }}
        onDeclined={() => setShowConsent(false)}
      />
    </View>
  );
}
