-- C端健康管理小程序：PostgreSQL + pgvector 核心数据库 Schema
-- 严格遵守零院内数据、无诊断结论字段、PIA 单独同意留痕、两段式指标流与单层归因约束

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

-- 1. 账户与会话（无 emp_id、无 web-view 注入）
CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    phone_hash      TEXT NOT NULL UNIQUE,
    phone_masked    VARCHAR(16) NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'LOCKED', 'DELETED')),
    locked_until    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at      TIMESTAMPTZ
);

CREATE TABLE user_profiles (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    display_name    VARCHAR(64) NOT NULL,
    relation_type   VARCHAR(16) NOT NULL DEFAULT 'SELF' CHECK (relation_type IN ('SELF', 'FAMILY')),
    health_goals    JSONB NOT NULL DEFAULT '[]'::jsonb,
    enrolled_type   VARCHAR(16) NOT NULL DEFAULT 'FREE' CHECK (enrolled_type IN ('FREE', 'PAID')),
    birth_year      SMALLINT,
    gender          VARCHAR(8),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 亲情代管授权范围（档案/指标/计划随访可单独勾选）
CREATE TABLE family_authorizations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id   UUID NOT NULL REFERENCES users(id),
    delegate_user_id UUID NOT NULL REFERENCES users(id),
    scope_profile   BOOLEAN NOT NULL DEFAULT FALSE,
    scope_indicator BOOLEAN NOT NULL DEFAULT FALSE,
    scope_journey   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_user_id, delegate_user_id)
);

CREATE TABLE auth_sessions (
    token_hash      TEXT PRIMARY KEY,
    user_id         UUID NOT NULL REFERENCES users(id),
    expires_at      TIMESTAMPTZ NOT NULL, -- 默认 30 天
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. 敏感信息单独同意与 PIA 留痕（覆盖率 100%，不捆绑总协议）
CREATE TABLE user_consent_log (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    consent_type    VARCHAR(32) NOT NULL CHECK (consent_type IN (
                        'HEALTH_PROFILE', 'REPORT_UPLOAD', 'WERUN',
                        'MEDICATION_DATA', 'AI_CHAT', 'SUBSCRIBE_PUSH'
                    )),
    doc_version     VARCHAR(32) NOT NULL,
    prompt_hash     CHAR(64) NOT NULL, -- SHA-256 弹窗文案快照哈希
    action          VARCHAR(16) NOT NULL CHECK (action IN ('GRANT', 'REVOKE')),
    ip_addr         INET,
    device_info     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_consent_user_type ON user_consent_log (user_id, consent_type, created_at DESC);

-- 3. 指标字典与 C1 两段式报告提取流（绝不设诊断结论列）
CREATE TABLE indicator_dict (
    indicator_code  VARCHAR(48) PRIMARY KEY,
    indicator_name  VARCHAR(64) NOT NULL,
    unit            VARCHAR(24) NOT NULL,
    ref_min         NUMERIC(12, 4),
    ref_max         NUMERIC(12, 4),
    category        VARCHAR(32) NOT NULL,
    edu_summary     TEXT NOT NULL -- 非诊疗科普说明
);

CREATE TABLE report_files (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    profile_id      UUID NOT NULL REFERENCES user_profiles(id),
    object_key      TEXT NOT NULL, -- 私有桶 ObjectKey，禁止存公网 URL
    file_mime       VARCHAR(64) NOT NULL,
    ingest_status   VARCHAR(24) NOT NULL DEFAULT 'PENDING' CHECK (ingest_status IN ('PENDING', 'EXTRACTED', 'CONFIRMED', 'FAILED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- C1 草稿表：未确认记录严禁进入趋势图、健康指数与预警引擎
CREATE TABLE extracted_draft (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id       UUID NOT NULL REFERENCES report_files(id),
    user_id         UUID NOT NULL REFERENCES users(id),
    indicator_code  VARCHAR(48) NOT NULL REFERENCES indicator_dict(indicator_code),
    value           NUMERIC(12, 4) NOT NULL,
    unit            VARCHAR(24) NOT NULL,
    evidence_bbox   JSONB, -- 原图证据框坐标
    source_type     VARCHAR(16) NOT NULL DEFAULT 'AI' CHECK (source_type = 'AI'),
    confirm_status  VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (confirm_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- C1 正式健康指标表：异常标记由服务端指标字典确定性重算
CREATE TABLE health_indicator_record (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    profile_id      UUID NOT NULL REFERENCES user_profiles(id),
    source_draft_id UUID UNIQUE REFERENCES extracted_draft(id),
    indicator_code  VARCHAR(48) NOT NULL REFERENCES indicator_dict(indicator_code),
    value           NUMERIC(12, 4) NOT NULL,
    unit            VARCHAR(24) NOT NULL,
    abnormal_flag   VARCHAR(16) NOT NULL CHECK (abnormal_flag IN ('NORMAL', 'HIGH', 'LOW')),
    source_channel  VARCHAR(16) NOT NULL CHECK (source_channel IN ('SELF_INPUT', 'REPORT_CONFIRMED')),
    measured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_indicator_user_time ON health_indicator_record (user_id, indicator_code, measured_at DESC);

-- 4. 量表评估（非临床风险评分）
CREATE TABLE scale_library (
    scale_code      VARCHAR(32) PRIMARY KEY, -- PHQ-9 / GAD-7 / ADL / MMSE
    title           VARCHAR(64) NOT NULL,
    items_json      JSONB NOT NULL,
    scoring_rules   JSONB NOT NULL
);

CREATE TABLE assessment_records (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    scale_code      VARCHAR(32) NOT NULL REFERENCES scale_library(scale_code),
    answers_json    JSONB NOT NULL,
    total_score     INTEGER NOT NULL,
    non_clinical_level VARCHAR(16) NOT NULL CHECK (non_clinical_level IN ('GREEN', 'YELLOW', 'ORANGE', 'RED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. 八模块方案（AI 须用户确认生效，阈值/频次/量表编码禁 LLM 自由生成）
CREATE TABLE care_plan_templates (
    template_code   VARCHAR(48) PRIMARY KEY,
    title           VARCHAR(64) NOT NULL,
    target_group    VARCHAR(32) NOT NULL, -- HYPERTENSION / DIABETES / DYSLIPIDEMIA / OBESITY / GENERAL
    followup_sla_h  SMALLINT NOT NULL,    -- 72h / 120h
    modules_json    JSONB NOT NULL
);

CREATE TABLE care_plan_instances (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    template_code   VARCHAR(48) NOT NULL REFERENCES care_plan_templates(template_code),
    status          VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'CLOSED')),
    source_type     VARCHAR(16) NOT NULL CHECK (source_type IN ('AI', 'SYSTEM')),
    modules_json    JSONB NOT NULL,
    confirmed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- S8：健康旅程时间轴聚合表（替代静态 plan/detail.tsx:309-368）
CREATE TABLE care_plan_journey (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id         UUID NOT NULL REFERENCES care_plan_instances(id),
    user_id         UUID NOT NULL REFERENCES users(id),
    node_type       VARCHAR(24) NOT NULL CHECK (node_type IN (
                        'FOLLOWUP', 'ASSESSMENT', 'EDUCATION', 'CHECKIN', 'MEDICATION', 'CONSULT'
                    )),
    title           VARCHAR(128) NOT NULL,
    target_ref      VARCHAR(128),
    scheduled_at    TIMESTAMPTZ NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DONE', 'MISSED')),
    missed_count    SMALLINT NOT NULL DEFAULT 0, -- 连续失访 3 次触发计划驱动预警
    completed_at    TIMESTAMPTZ
);
CREATE INDEX idx_journey_user_sched ON care_plan_journey (user_id, scheduled_at ASC);

-- 6. 服药打卡（同日同药同时点严格幂等、不可撤销）与日常记录
CREATE TABLE medication_checkin (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    med_id          VARCHAR(48) NOT NULL,
    checkin_date    DATE NOT NULL,
    time_slot       VARCHAR(16) NOT NULL, -- MORNING / NOON / EVENING / BEDTIME
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, med_id, checkin_date, time_slot)
);

CREATE TABLE daily_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    log_type        VARCHAR(16) NOT NULL CHECK (log_type IN ('WATER', 'SLEEP', 'EXERCISE', 'SYMPTOM', 'DIET')),
    value_num       NUMERIC(10, 2),
    unit            VARCHAR(16), -- ml / h / min
    note            TEXT,
    source_channel  VARCHAR(16) NOT NULL DEFAULT 'APP' CHECK (source_channel IN ('APP', 'PUSH_CARD')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. C2 服务商城（价格服务端签名、禁默认勾选自动续费）
CREATE TABLE service_packages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title               VARCHAR(128) NOT NULL,
    category            VARCHAR(32) NOT NULL,
    description         TEXT NOT NULL DEFAULT '',
    price_cents         INTEGER NOT NULL CHECK (price_cents >= 0),
    valid_days          INTEGER NOT NULL,
    items_json          JSONB NOT NULL,
    device_types_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    coach_team_id       VARCHAR(64) NOT NULL DEFAULT 'team_bp_01',
    human_services_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    ai_task_rules_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    review_status       VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (review_status IN ('DRAFT', 'PENDING_REVIEW', 'PUBLISHED', 'OFFLINE')),
    created_by          UUID REFERENCES admin_users(id),
    reviewed_by         UUID REFERENCES admin_users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE service_orders (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    package_id      UUID NOT NULL REFERENCES service_packages(id),
    amount_cents    INTEGER NOT NULL, -- 仅服务端重算
    price_signature CHAR(64) NOT NULL, -- HMAC-SHA256 服务端签名
    auto_renew      BOOLEAN NOT NULL DEFAULT FALSE,
    status          VARCHAR(16) NOT NULL DEFAULT 'CREATED' CHECK (status IN ('CREATED', 'PAID', 'CANCELLED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8. C3 宣教中心（视频先审后发 + RAG 向量）
CREATE TABLE education_contents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title           VARCHAR(128) NOT NULL,
    media_type      VARCHAR(16) NOT NULL CHECK (media_type IN ('ARTICLE', 'VIDEO')),
    category        VARCHAR(32) NOT NULL,
    cover_key       TEXT,
    media_key       TEXT,
    body_text       TEXT,
    embedding       vector(1536),
    review_status   VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (review_status IN ('DRAFT', 'PENDING_REVIEW', 'PUBLISHED')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE education_progress (
    user_id         UUID NOT NULL REFERENCES users(id),
    content_id      UUID NOT NULL REFERENCES education_contents(id),
    progress_pct    SMALLINT NOT NULL CHECK (progress_pct BETWEEN 0 AND 100),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, content_id)
);

-- 9. C4 统一会话（AI 先答 → 转人工闸门，转人工后 AI 硬禁言）
CREATE TABLE chat_sessions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    state           VARCHAR(16) NOT NULL DEFAULT 'AI_ACTIVE' CHECK (state IN ('AI_ACTIVE', 'QUEUING', 'HUMAN_ACTIVE', 'CLOSED')),
    handoff_reason  VARCHAR(64),
    agent_id        VARCHAR(64),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE chat_messages (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      UUID NOT NULL REFERENCES chat_sessions(id),
    sender_role     VARCHAR(16) NOT NULL CHECK (sender_role IN ('USER', 'AI', 'HUMAN', 'SYSTEM')),
    source_type     VARCHAR(16) NOT NULL CHECK (source_type IN ('AI', 'HUMAN', 'SYSTEM')),
    content         TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. C5 分享归因（单层服务分配，严禁建返利/分佣/层级表）
CREATE TABLE share_attributions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    invitee_user_id UUID NOT NULL UNIQUE REFERENCES users(id),
    referrer_id     VARCHAR(64) NOT NULL,
    service_team_id VARCHAR(64) NOT NULL,
    content_ref     VARCHAR(64),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 11. C6a 主动触达频控 & C6b 微信运动 31 天步数 & C6c 空档案引导忽略
CREATE TABLE push_quota_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    push_type       VARCHAR(32) NOT NULL,
    push_date       DATE NOT NULL,
    sent_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, push_type, push_date)
);

CREATE TABLE werun_steps (
    user_id         UUID NOT NULL REFERENCES users(id),
    step_date       DATE NOT NULL,
    step_count      INTEGER NOT NULL CHECK (step_count >= 0),
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, step_date)
);

CREATE TABLE empty_archive_dismissals (
    user_id         UUID PRIMARY KEY REFERENCES users(id),
    dismissed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 12. 5.1 评估推送月度上限留痕（默认上限 2 次/月，可配置）
CREATE TABLE IF NOT EXISTS assessment_push_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    push_month      CHAR(7) NOT NULL, -- YYYY-MM
    sent_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_assessment_push_user_month ON assessment_push_logs (user_id, push_month);

-- 13. 后台 4 角色 RBAC 与不可篡改审计日志（与 C 端账号域物理隔离）
CREATE TABLE IF NOT EXISTS admin_users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username        VARCHAR(64) NOT NULL UNIQUE,
    password_hash   TEXT NOT NULL,
    role            VARCHAR(32) NOT NULL CHECK (role IN (
                        'SUPER_ADMIN', 'OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'HEALTH_COACH'
                    )),
    team_id         VARCHAR(64),
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash      TEXT PRIMARY KEY,
    admin_id        UUID NOT NULL REFERENCES admin_users(id),
    role            VARCHAR(32) NOT NULL,
    expires_at      TIMESTAMPTZ NOT NULL, -- 短有效期 4 小时，独立于 C 端 Token
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS admin_audit_log (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    admin_id        UUID NOT NULL REFERENCES admin_users(id),
    role            VARCHAR(32) NOT NULL,
    action          VARCHAR(64) NOT NULL,
    target_type     VARCHAR(32) NOT NULL,
    target_id       VARCHAR(64) NOT NULL,
    before_json     JSONB,
    after_json      JSONB,
    ip_addr         INET,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_admin_audit_time ON admin_audit_log (created_at DESC);

-- 14. 运营可配置的 AI 对话上下文与输出模版（双人复核先审后发，不可覆盖系统安全底线）
CREATE TABLE IF NOT EXISTS ai_prompt_templates (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    template_code       VARCHAR(48) NOT NULL UNIQUE,
    title               VARCHAR(128) NOT NULL,
    scene_keywords_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    context_prompt      TEXT NOT NULL,
    output_template     TEXT NOT NULL,
    priority            INTEGER NOT NULL DEFAULT 10,
    review_status       VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (review_status IN ('DRAFT', 'PENDING_REVIEW', 'PUBLISHED', 'OFFLINE')),
    created_by          UUID REFERENCES admin_users(id),
    reviewed_by         UUID REFERENCES admin_users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_prompt_tpl_status_prio ON ai_prompt_templates (review_status, priority DESC);

-- 15. 可编排服务包：外部硬件设备绑定、遥测读数与人机协同服务工单
CREATE TABLE IF NOT EXISTS hardware_devices (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    device_type     VARCHAR(32) NOT NULL CHECK (device_type IN (
                        'BP_MONITOR', 'GLUCOMETER', 'BODY_SCALE', 'ECG_PATCH', 'SPO2_OXIMETER', 'SMART_WATCH'
                    )),
    vendor_code     VARCHAR(32) NOT NULL,
    device_sn       VARCHAR(64) NOT NULL,
    device_name     VARCHAR(128) NOT NULL,
    bind_status     VARCHAR(16) NOT NULL DEFAULT 'BOUND' CHECK (bind_status IN ('BOUND', 'UNBOUND')),
    last_sync_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, device_sn)
);

CREATE TABLE IF NOT EXISTS device_readings (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id),
    device_id       UUID NOT NULL REFERENCES hardware_devices(id),
    device_type     VARCHAR(32) NOT NULL,
    package_id      UUID REFERENCES service_packages(id),
    metrics_json    JSONB NOT NULL,
    source_type     VARCHAR(24) NOT NULL DEFAULT 'HARDWARE_DEVICE',
    abnormal_flag   VARCHAR(16) NOT NULL DEFAULT 'NORMAL' CHECK (abnormal_flag IN ('NORMAL', 'HIGH', 'LOW')),
    measured_at     TIMESTAMPTZ NOT NULL,
    synced_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_device_readings_user_time ON device_readings (user_id, measured_at DESC);

CREATE TABLE IF NOT EXISTS service_tasks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id            UUID REFERENCES service_orders(id),
    package_id          UUID REFERENCES service_packages(id),
    user_id             UUID NOT NULL REFERENCES users(id),
    team_id             VARCHAR(64) NOT NULL DEFAULT 'team_bp_01',
    assigned_coach_id   UUID REFERENCES admin_users(id),
    task_type           VARCHAR(16) NOT NULL CHECK (task_type IN ('HUMAN', 'AI')),
    task_code           VARCHAR(64) NOT NULL,
    title               VARCHAR(128) NOT NULL,
    trigger_source      VARCHAR(32) NOT NULL DEFAULT 'ORDER_PAID',
    status              VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'IN_PROGRESS', 'DONE', 'CANCELLED')),
    input_payload_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_text         TEXT,
    source_type         VARCHAR(16) NOT NULL CHECK (source_type IN ('HUMAN', 'AI')),
    due_at              TIMESTAMPTZ,
    completed_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_service_tasks_team_status ON service_tasks (team_id, status, created_at DESC);
