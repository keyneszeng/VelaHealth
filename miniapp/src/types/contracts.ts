import React from 'react';

export type SourceType = 'AI' | 'HUMAN' | 'SYSTEM';

export type ConsentType =
  | 'HEALTH_PROFILE'
  | 'REPORT_UPLOAD'
  | 'WERUN'
  | 'MEDICATION_DATA'
  | 'AI_CHAT'
  | 'SUBSCRIBE_PUSH';

export interface IndicatorDraftItem {
  draft_id: string;
  indicator_code: string;
  value: number;
  unit: string;
  evidence_bbox: { line: number; span: [number, number]; snippet: string };
  source_type: 'AI';
  confirm_status: 'PENDING' | 'CONFIRMED' | 'REJECTED';
}

export interface FormalIndicatorRecord {
  id: string;
  indicator_code: string;
  value: number;
  unit: string;
  abnormal_flag: 'NORMAL' | 'HIGH' | 'LOW';
  source_channel: 'SELF_INPUT' | 'REPORT_CONFIRMED';
  measured_at: string;
}

export interface JourneyNode {
  id: string;
  plan_id: string;
  node_type: 'FOLLOWUP' | 'ASSESSMENT' | 'EDUCATION' | 'CHECKIN' | 'MEDICATION' | 'CONSULT';
  title: string;
  target_ref: string | null;
  scheduled_at: string;
  status: 'PENDING' | 'DONE' | 'MISSED';
  missed_count: number;
}

export interface ChatMessageItem {
  id: string;
  sender_role: 'USER' | 'AI' | 'HUMAN' | 'SYSTEM';
  source_type: SourceType;
  content: string;
}

export interface HumanServiceRule {
  code: string;
  title: string;
  freq: string;
}

export interface AiTaskRule {
  task_code: string;
  title: string;
  trigger: 'ON_DEVICE_SYNC' | 'MANUAL' | 'SCHEDULED';
  template_code: string;
  instruction: string;
}

export interface ServicePackageItem {
  id: string;
  title: string;
  category: string;
  description?: string;
  price_cents: number;
  valid_days: number;
  items_json: string;
  device_types?: string[];
  coach_team_id?: string;
  human_services?: HumanServiceRule[];
  ai_task_rules?: AiTaskRule[];
}

export interface MyServiceOrderItem {
  order_id: string;
  package_id: string;
  title: string;
  valid_days: number;
  amount_cents: number;
  auto_renew: boolean;
  device_types?: string[];
  coach_team_id?: string;
  ai_task_rules?: AiTaskRule[];
  tasks?: {
    id: string;
    task_type: 'HUMAN' | 'AI';
    title: string;
    status: string;
    source_type: SourceType;
    result_text: string | null;
  }[];
}

export interface HardwareDeviceItem {
  id: string;
  device_type: string;
  vendor_code: string;
  device_sn: string;
  device_name: string;
  bind_status: string;
  last_sync_at: string | null;
}

export interface EducationItem {
  id: string;
  title: string;
  media_type: 'ARTICLE' | 'VIDEO';
  category: string;
}
