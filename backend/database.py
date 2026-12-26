"""
SQLite 运行时存储（1:1 映射 db/schema.sql 的 PostgreSQL 核心约束，便于沙箱内零依赖运行与自动化验证）
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

DEFAULT_DB_PATH = os.environ.get("HEALTH_C_DB_PATH", os.path.join(os.path.dirname(__file__), "health_c.db"))


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            phone_hash TEXT NOT NULL UNIQUE,
            phone_masked TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_profiles (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            display_name TEXT NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'SELF',
            health_goals TEXT NOT NULL DEFAULT '[]',
            enrolled_type TEXT NOT NULL DEFAULT 'FREE',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS family_authorizations (
            id TEXT PRIMARY KEY,
            owner_user_id TEXT NOT NULL,
            delegate_user_id TEXT NOT NULL,
            scope_profile INTEGER NOT NULL DEFAULT 0,
            scope_indicator INTEGER NOT NULL DEFAULT 0,
            scope_journey INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (owner_user_id, delegate_user_id)
        );

        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            expires_at REAL NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_consent_log (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            consent_type TEXT NOT NULL,
            doc_version TEXT NOT NULL,
            prompt_hash TEXT NOT NULL,
            action TEXT NOT NULL,
            ip_addr TEXT,
            device_info TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS indicator_dict (
            indicator_code TEXT PRIMARY KEY,
            indicator_name TEXT NOT NULL,
            unit TEXT NOT NULL,
            ref_min REAL,
            ref_max REAL,
            category TEXT NOT NULL,
            edu_summary TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS report_files (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            object_key TEXT NOT NULL,
            ingest_status TEXT NOT NULL DEFAULT 'EXTRACTED',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS extracted_draft (
            id TEXT PRIMARY KEY,
            report_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            indicator_code TEXT NOT NULL,
            value REAL NOT NULL,
            unit TEXT NOT NULL,
            evidence_bbox TEXT,
            source_type TEXT NOT NULL DEFAULT 'AI',
            confirm_status TEXT NOT NULL DEFAULT 'PENDING',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS health_indicator_record (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            source_draft_id TEXT UNIQUE,
            indicator_code TEXT NOT NULL,
            value REAL NOT NULL,
            unit TEXT NOT NULL,
            abnormal_flag TEXT NOT NULL,
            source_channel TEXT NOT NULL,
            measured_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS scale_library (
            scale_code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            items_json TEXT NOT NULL,
            scoring_rules TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS care_plan_templates (
            template_code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            target_group TEXT NOT NULL,
            followup_sla_h INTEGER NOT NULL,
            modules_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assessment_records (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            scale_code TEXT NOT NULL,
            total_score INTEGER NOT NULL,
            non_clinical_level TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assessment_push_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            push_month TEXT NOT NULL,
            sent_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS care_plan_instances (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            template_code TEXT NOT NULL,
            followup_sla_h INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'DRAFT',
            source_type TEXT NOT NULL,
            modules_json TEXT NOT NULL,
            confirmed_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS care_plan_journey (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            node_type TEXT NOT NULL,
            title TEXT NOT NULL,
            target_ref TEXT,
            scheduled_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            missed_count INTEGER NOT NULL DEFAULT 0,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS medication_checkin (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            med_id TEXT NOT NULL,
            checkin_date TEXT NOT NULL,
            time_slot TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            UNIQUE (user_id, med_id, checkin_date, time_slot)
        );

        CREATE TABLE IF NOT EXISTS daily_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            log_type TEXT NOT NULL,
            value_num REAL,
            unit TEXT,
            note TEXT,
            source_channel TEXT NOT NULL DEFAULT 'APP',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS service_packages (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            price_cents INTEGER NOT NULL,
            valid_days INTEGER NOT NULL,
            items_json TEXT NOT NULL,
            device_types_json TEXT NOT NULL DEFAULT '[]',
            coach_team_id TEXT NOT NULL DEFAULT 'team_bp_01',
            human_services_json TEXT NOT NULL DEFAULT '[]',
            ai_task_rules_json TEXT NOT NULL DEFAULT '[]',
            review_status TEXT NOT NULL,
            created_by TEXT,
            reviewed_by TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS hardware_devices (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            device_type TEXT NOT NULL,
            vendor_code TEXT NOT NULL,
            device_sn TEXT NOT NULL,
            device_name TEXT NOT NULL,
            bind_status TEXT NOT NULL DEFAULT 'BOUND',
            last_sync_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, device_sn)
        );

        CREATE TABLE IF NOT EXISTS device_readings (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            device_type TEXT NOT NULL,
            package_id TEXT,
            metrics_json TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'HARDWARE_DEVICE',
            abnormal_flag TEXT NOT NULL DEFAULT 'NORMAL',
            measured_at TEXT NOT NULL,
            synced_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS service_tasks (
            id TEXT PRIMARY KEY,
            order_id TEXT,
            package_id TEXT,
            user_id TEXT NOT NULL,
            team_id TEXT NOT NULL DEFAULT 'team_bp_01',
            assigned_coach_id TEXT,
            task_type TEXT NOT NULL,
            task_code TEXT NOT NULL,
            title TEXT NOT NULL,
            trigger_source TEXT NOT NULL DEFAULT 'ORDER_PAID',
            status TEXT NOT NULL DEFAULT 'PENDING',
            input_payload_json TEXT NOT NULL DEFAULT '{}',
            result_text TEXT,
            source_type TEXT NOT NULL,
            due_at TEXT,
            completed_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS service_orders (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            package_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            price_signature TEXT NOT NULL,
            auto_renew INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'CREATED',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS education_contents (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            media_type TEXT NOT NULL,
            category TEXT NOT NULL,
            media_key TEXT,
            review_status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS education_progress (
            user_id TEXT NOT NULL,
            content_id TEXT NOT NULL,
            progress_pct INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, content_id)
        );

        CREATE TABLE IF NOT EXISTS chat_sessions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'AI_ACTIVE',
            handoff_reason TEXT,
            agent_id TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            source_type TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS share_attributions (
            id TEXT PRIMARY KEY,
            invitee_user_id TEXT NOT NULL UNIQUE,
            referrer_id TEXT NOT NULL,
            service_team_id TEXT NOT NULL,
            content_ref TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS push_quota_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            push_type TEXT NOT NULL,
            push_date TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            UNIQUE (user_id, push_type, push_date)
        );

        CREATE TABLE IF NOT EXISTS werun_steps (
            user_id TEXT NOT NULL,
            step_date TEXT NOT NULL,
            step_count INTEGER NOT NULL,
            synced_at TEXT NOT NULL,
            PRIMARY KEY (user_id, step_date)
        );

        CREATE TABLE IF NOT EXISTS admin_users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            team_id TEXT,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS admin_sessions (
            token_hash TEXT PRIMARY KEY,
            admin_id TEXT NOT NULL,
            role TEXT NOT NULL,
            expires_at REAL NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS admin_audit_log (
            id TEXT PRIMARY KEY,
            admin_id TEXT NOT NULL,
            role TEXT NOT NULL,
            action TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            before_json TEXT,
            after_json TEXT,
            ip_addr TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS empty_archive_dismissals (
            user_id TEXT PRIMARY KEY,
            dismissed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ai_prompt_templates (
            id TEXT PRIMARY KEY,
            template_code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            scene_keywords_json TEXT NOT NULL DEFAULT '[]',
            context_prompt TEXT NOT NULL,
            output_template TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 10,
            review_status TEXT NOT NULL DEFAULT 'DRAFT',
            created_by TEXT,
            reviewed_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    # 预置客观指标字典与受控商品/宣教种子数据（仅配置元数据，不含用户假健康数据）
    indicators = [
        ("SBP", "收缩压", "mmHg", 90.0, 139.0, "血压", "日常保持低盐饮食与规律监测。"),
        ("DBP", "舒张压", "mmHg", 60.0, 89.0, "血压", "记录不同时段血压便于观察趋势。"),
        ("FPG", "空腹血糖", "mmol/L", 3.9, 6.1, "血糖", "注意餐食碳水搭配与规律作息。"),
        ("HBA1C", "糖化血红蛋白", "%", 4.0, 6.0, "血糖", "反映近 2-3 个月平均血糖水平。"),
        ("LDL_C", "低密度脂蛋白", "mmol/L", 0.0, 3.37, "血脂", "建议均衡膳食并适度开展有氧活动。"),
        ("TC", "总胆固醇", "mmol/L", 0.0, 5.18, "血脂", "可结合运动与膳食习惯持续关注。"),
        ("BMI", "体重指数", "kg/m2", 18.5, 23.9, "体征", "用于衡量身高与体重的相对比例。"),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO indicator_dict
        (indicator_code, indicator_name, unit, ref_min, ref_max, category, edu_summary)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        indicators,
    )

    # 兼容已有 SQLite 库：幂等补齐 service_packages 新增列
    existing_pkg_cols = {row[1] for row in cur.execute("PRAGMA table_info(service_packages)").fetchall()}
    for col_name, col_def in [
        ("description", "TEXT NOT NULL DEFAULT ''"),
        ("device_types_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("coach_team_id", "TEXT NOT NULL DEFAULT 'team_bp_01'"),
        ("human_services_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("ai_task_rules_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("created_by", "TEXT"),
        ("reviewed_by", "TEXT"),
        ("updated_at", "TEXT"),
    ]:
        if col_name not in existing_pkg_cols:
            cur.execute(f"ALTER TABLE service_packages ADD COLUMN {col_name} {col_def}")

    bp_human_services = [
        {"code": "INTAKE_ASSESS", "title": "健管师建档与方案沟通", "freq": "入组 1 次"},
        {"code": "BIWEEKLY_FOLLOWUP", "title": "双周一对一随访与异常复核", "freq": "每 2 周 1 次"},
    ]
    bp_ai_tasks = [
        {
            "task_code": "BP_DEVICE_SUMMARY",
            "title": "硬件血压读数通俗解读",
            "trigger": "ON_DEVICE_SYNC",
            "template_code": "BP_GUIDE",
            "instruction": "结合本次与近期血压计读数，用通俗语言总结波动趋势与生活作息提醒，不做疾病诊断或用药调整建议。",
        },
        {
            "task_code": "BP_WEEKLY_CARE",
            "title": "周期健康习惯周报",
            "trigger": "MANUAL",
            "template_code": "BP_GUIDE",
            "instruction": "基于最近 7 天设备读数生成低盐饮食、规律运动与自测姿势提醒周报。",
        },
    ]
    packages = [
        (
            "pkg_bp_basic",
            "血压管理基础服务包（90天）",
            "慢病管理",
            "连接智能血压计与体脂秤自动采集读数，关联血压健管师团队周期随访，并由 AI 大模型生成趋势解读与习惯周报。",
            19900,
            90,
            json.dumps(["健管师建档", "12次随访提醒", "智能血压计同步", "AI趋势解读"], ensure_ascii=False),
            json.dumps(["BP_MONITOR", "BODY_SCALE"], ensure_ascii=False),
            "team_bp_01",
            json.dumps(bp_human_services, ensure_ascii=False),
            json.dumps(bp_ai_tasks, ensure_ascii=False),
            "PUBLISHED",
            "admin_ops",
            "admin_comp",
            "2026-12-26T00:00:00Z",
        ),
        (
            "pkg_draft_01",
            "未审核草稿服务包",
            "慢病管理",
            "待合规复核上架。",
            9900,
            30,
            json.dumps(["待审核"], ensure_ascii=False),
            json.dumps(["BP_MONITOR"], ensure_ascii=False),
            "team_bp_01",
            json.dumps([{"code": "INTAKE", "title": "基础健管师建档", "freq": "1次"}], ensure_ascii=False),
            json.dumps([], ensure_ascii=False),
            "DRAFT",
            "admin_ops",
            None,
            "2026-12-26T00:00:00Z",
        ),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO service_packages
        (id, title, category, description, price_cents, valid_days, items_json,
         device_types_json, coach_team_id, human_services_json, ai_task_rules_json,
         review_status, created_by, reviewed_by, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        packages,
    )

    edus = [
        ("edu_pub_video", "家庭自测血压的正确姿势", "VIDEO", "血压管理", "private/edu/bp_guide.mp4", "PUBLISHED"),
        ("edu_pub_article", "减盐饮食日常实用技巧", "ARTICLE", "膳食营养", "private/edu/low_salt.md", "PUBLISHED"),
        ("edu_pending_video", "待审核宣教视频", "VIDEO", "运动指导", "private/edu/pending.mp4", "PENDING_REVIEW"),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO education_contents
        (id, title, media_type, category, media_key, review_status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        edus,
    )

    import hashlib
    def _pw_hash(pw: str) -> str:
        import secrets as _secrets
        salt = _secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 100000).hex()
        return f"pbkdf2_sha256${salt.hex()}${digest}"

    admins = [
        ("adm_super", "super_admin", _pw_hash("Admin@2026!"), "SUPER_ADMIN", None, "ACTIVE", "2026-12-25T00:00:00Z"),
        ("adm_ops", "ops_editor", _pw_hash("Ops@2026!"), "OPS_EDITOR", None, "ACTIVE", "2026-12-25T00:00:00Z"),
        ("adm_comp", "compliance_reviewer", _pw_hash("Comp@2026!"), "COMPLIANCE_REVIEWER", None, "ACTIVE", "2026-12-25T00:00:00Z"),
        ("adm_coach", "health_coach", _pw_hash("Coach@2026!"), "HEALTH_COACH", "team_bp_01", "ACTIVE", "2026-12-25T00:00:00Z"),
    ]
    cur.executemany(
        '''
        INSERT OR IGNORE INTO admin_users
        (id, username, password_hash, role, team_id, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ''',
        admins,
    )

    prompt_templates = [
        (
            "pt_bp_diet",
            "BP_DIET_QNA",
            "血压与减盐饮食科普模版",
            json.dumps(["血压", "高血压", "收缩压", "舒张压", "减盐", "低盐", "饮食"], ensure_ascii=False),
            "聚焦日常家庭血压监测习惯、低盐均衡饮食和作息建议，语气温和通俗；不替代医生判断。",
            "1. 核心科普要点\n2. 今日可执行小建议（2条）\n3. 温馨提示：何时记录并咨询健管师或线下就医",
            100,
            "PUBLISHED",
            "adm_ops",
            "adm_comp",
            "2026-12-26T00:00:00Z",
            "2026-12-26T00:00:00Z",
        ),
        (
            "pt_general",
            "GENERAL_CHAT",
            "通用健康管理对话模版",
            json.dumps([], ensure_ascii=False),
            "面向 C 端用户的通用健康管理对话，鼓励持续记录客观指标、饮水睡眠运动，并适时引导人工健管师。",
            "1. 简短回应用户问题\n2. 通用生活方式参考\n3. 引导下一步动作（记录指标或咨询健管师）",
            1,
            "PUBLISHED",
            "adm_ops",
            "adm_comp",
            "2026-12-26T00:00:00Z",
            "2026-12-26T00:00:00Z",
        ),
        (
            "pt_sleep_draft",
            "SLEEP_GUIDE_DRAFT",
            "睡眠作息引导模版（待审草稿）",
            json.dumps(["睡眠", "失眠", "熬夜", "早醒"], ensure_ascii=False),
            "引导用户记录近7天入睡时间、醒来时间及睡前习惯。",
            "1. 作息观察重点\n2. 睡前放松建议\n3. 打卡引导",
            80,
            "PENDING_REVIEW",
            "adm_ops",
            None,
            "2026-12-26T00:00:00Z",
            "2026-12-26T00:00:00Z",
        ),
    ]
    cur.executemany(
        '''
        INSERT OR IGNORE INTO ai_prompt_templates
        (id, template_code, title, scene_keywords_json, context_prompt, output_template, priority, review_status, created_by, reviewed_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        prompt_templates,
    )

    conn.commit()
    conn.close()


@contextmanager
def get_conn(db_path: str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
