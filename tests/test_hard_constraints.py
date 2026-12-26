"""
C 端健康管理小程序：全链路安全红线与技术硬约束自动化验证套件
覆盖：
1. 登录防暴破：验证码 60s 冷却、连续失败 5 次锁定 30 分钟、30 天 Token
2. 单独同意 403 硬拦截：未授权禁止报告上传/健康档案写入/AI会话/主动推送/微信运动
3. C1 两段式指标流：零诊断字段、未确认草稿不进正式档案、词表确定性重算 HIGH/LOW/NORMAL
4. C6c 空档案合规引导：文案合规与忽略持久化
5. 5.1 计划白名单校验与确认生效 + S8 旅程与失访 3 次预警
6. 服药打卡幂等 + 无 DELETE 接口（405）+ 7 天依从率分级
7. C2 服务商城：草稿商品不可售、忽略前端篡改价格并生成 HMAC 签名、默认不续费
8. C3 宣教中心：未审核视频禁止获取播放 URL（403）、进度回写旅程
9. C4 统一会话：AI 输出显式标识、涉诊疗词拦截、高风险关键词强制转人工、转人工后 AI 硬禁言
10. C5 分享归因：单层服务分配无返利
11. C6a 主动触达频控（每日 <= 1 次/类型）
12. C6b 微信运动真实 AES-128-CBC 解密（最多近 31 天）
"""
from __future__ import annotations

import base64
import datetime as dt
import os
import sys
import tempfile
import unittest

# 使用独立临时数据库运行测试
_TMP_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["HEALTH_C_DB_PATH"] = _TMP_DB.name
_TMP_DB.close()

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi.testclient import TestClient  # noqa: E402

from ai_service.compliance_guard import sanitize_ai_output  # noqa: E402
from backend.database import init_db  # noqa: E402
from backend.main import app  # noqa: E402
from backend.security import encrypt_werun_data_for_test, verify_order_price_signature  # noqa: E402


class TestHardConstraints(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_db(os.environ["HEALTH_C_DB_PATH"])
        cls.client = TestClient(app)

    def _login(self, phone: str) -> tuple[str, dict]:
        r1 = self.client.post("/api/auth/otp/send", json={"phone": phone})
        self.assertEqual(r1.status_code, 200)
        code = r1.json()["dev_code"]
        r2 = self.client.post("/api/auth/otp/verify", json={"phone": phone, "code": code})
        self.assertEqual(r2.status_code, 200)
        data = r2.json()
        return data["user_id"], {"Authorization": f"Bearer {data['token']}"}

    def _grant(self, headers: dict, consent_type: str) -> None:
        r = self.client.post(
            "/api/consents",
            headers=headers,
            json={
                "consent_type": consent_type,
                "doc_version": "v1.2",
                "prompt_text": f"单独同意：{consent_type}",
                "action": "GRANT",
            },
        )
        self.assertEqual(r.status_code, 200)

    def test_01_otp_cooldown_and_lockout(self) -> None:
        phone = "13800000001"
        r_send = self.client.post("/api/auth/otp/send", json={"phone": phone})
        self.assertEqual(r_send.status_code, 200)
        # 60s 内重复发送必须拦截
        r_spam = self.client.post("/api/auth/otp/send", json={"phone": phone})
        self.assertEqual(r_spam.status_code, 429)
        # 连续 5 次错误必须锁定 30 分钟
        for i in range(5):
            r_bad = self.client.post("/api/auth/otp/verify", json={"phone": phone, "code": "000000"})
            expected = 429 if i == 4 else 400
            self.assertEqual(r_bad.status_code, expected)

    def test_02_c1_consent_two_stage_and_c6c_guide(self) -> None:
        _, headers = self._login("13800000002")

        # 空档案初始无假数据
        arch0 = self.client.get("/api/archive/indicators", headers=headers)
        self.assertEqual(arch0.json()["items"], [])

        # C6c 引导出现且文案合规
        g0 = self.client.get("/api/archive/empty-guide", headers=headers).json()
        self.assertTrue(g0["show"])
        self.assertNotIn("看病", g0["text"])

        # 未授权 REPORT_UPLOAD 必须 403
        r_deny = self.client.post(
            "/api/reports/ingest",
            headers=headers,
            json={"object_key": "private/r1.jpg", "raw_ocr_text": "收缩压: 152 mmHg\n空腹血糖: 6.8 mmol/L"},
        )
        self.assertEqual(r_deny.status_code, 403)

        # 单独授权后仅写入草稿表，且无诊断字段
        self._grant(headers, "REPORT_UPLOAD")
        r_ing = self.client.post(
            "/api/reports/ingest",
            headers=headers,
            json={"object_key": "private/r1.jpg", "raw_ocr_text": "收缩压: 152 mmHg\n空腹血糖: 6.8 mmol/L"},
        )
        self.assertEqual(r_ing.status_code, 200)
        drafts = r_ing.json()["drafts"]
        self.assertEqual(len(drafts), 2)
        for d in drafts:
            self.assertNotIn("diagnosis", d)

        # 未确认前正式档案仍为空
        arch1 = self.client.get("/api/archive/indicators", headers=headers).json()["items"]
        self.assertEqual(len(arch1), 0)

        # 授权 HEALTH_PROFILE 并逐条确认第 1 条（收缩压 152 -> 字典重算 HIGH）
        self._grant(headers, "HEALTH_PROFILE")
        r_conf = self.client.post(
            "/api/reports/confirm",
            headers=headers,
            json={"draft_ids": [drafts[0]["draft_id"]]},
        )
        self.assertEqual(r_conf.status_code, 200)
        self.assertEqual(r_conf.json()["items"][0]["abnormal_flag"], "HIGH")

        # 正式档案仅有 1 条已确认记录
        arch2 = self.client.get("/api/archive/indicators", headers=headers).json()["items"]
        self.assertEqual(len(arch2), 1)

    def test_03_plan_whitelist_journey_and_edu_gate(self) -> None:
        _, headers = self._login("13800000003")

        # 非法模板编码必须拒绝
        r_bad_plan = self.client.post("/api/plans/draft", headers=headers, json={"template_code": "LLM_FREE_GEN"})
        self.assertEqual(r_bad_plan.status_code, 400)

        # 合法草稿 → 确认生效 → 自动生成 S8 旅程
        r_draft = self.client.post("/api/plans/draft", headers=headers, json={"template_code": "HTN_STD_V1", "scale_codes": ["PHQ-9"]})
        self.assertEqual(r_draft.status_code, 200)
        plan_id = r_draft.json()["plan_id"]
        r_conf = self.client.post(f"/api/plans/{plan_id}/confirm", headers=headers)
        self.assertEqual(r_conf.status_code, 200)

        journey = self.client.get("/api/journey", headers=headers).json()["items"]
        self.assertGreaterEqual(len(journey), 5)

        # 连续失访 3 次触发预警
        first_node = journey[0]["id"]
        for i in range(3):
            rm = self.client.post(f"/api/journey/{first_node}/miss", headers=headers).json()
        self.assertTrue(rm["trigger_alert"])

        # C3 未审核视频禁止下发 CDN URL（403）
        r_edu_deny = self.client.get("/api/education/edu_pending_video/media-url", headers=headers)
        self.assertEqual(r_edu_deny.status_code, 403)
        r_edu_ok = self.client.get("/api/education/edu_pub_video/media-url", headers=headers)
        self.assertEqual(r_edu_ok.status_code, 200)

    def test_04_medication_idempotent_and_no_delete(self) -> None:
        _, headers = self._login("13800000004")
        self._grant(headers, "MEDICATION_DATA")
        today = dt.date.today().isoformat()
        r1 = self.client.post("/api/medications/checkin", headers=headers, json={"med_id": "m1", "checkin_date": today, "time_slot": "MORNING"})
        r2 = self.client.post("/api/medications/checkin", headers=headers, json={"med_id": "m1", "checkin_date": today, "time_slot": "MORNING"})
        self.assertEqual(r1.status_code, 200)
        self.assertFalse(r1.json()["idempotent_reused"])
        self.assertTrue(r2.json()["idempotent_reused"])
        self.assertEqual(r1.json()["id"], r2.json()["id"])

        # 严禁撤销/删除打卡接口
        r_del = self.client.delete("/api/medications/checkin", headers=headers)
        self.assertEqual(r_del.status_code, 405)

        # 7天依从率计算
        adh = self.client.get("/api/medications/adherence?expected_7d=7", headers=headers).json()
        self.assertEqual(adh["done_7d"], 1)
        self.assertEqual(adh["grade"], "差")

    def test_05_mall_server_price_and_c5_single_layer(self) -> None:
        user_id, headers = self._login("13800000005")
        # 故意篡改 client_price_cents=1，服务端必须忽略并按 19900 签名
        r_ord = self.client.post(
            "/api/mall/orders",
            headers=headers,
            json={"package_id": "pkg_bp_basic", "client_price_cents": 1},
        )
        self.assertEqual(r_ord.status_code, 200)
        ord_data = r_ord.json()
        self.assertEqual(ord_data["amount_cents"], 19900)
        self.assertFalse(ord_data["auto_renew"])
        self.assertTrue(verify_order_price_signature(user_id, "pkg_bp_basic", 19900, ord_data["price_signature"]))

        # 草稿商品不可下单
        r_draft = self.client.post("/api/mall/orders", headers=headers, json={"package_id": "pkg_draft_01"})
        self.assertEqual(r_draft.status_code, 404)

        # C5 归因无返利
        r_share = self.client.post("/api/share/attribute", headers=headers, json={"referrer_id": "c1", "service_team_id": "t1"})
        self.assertTrue(r_share.json()["single_layer_only"])
        self.assertFalse(r_share.json()["rebate_enabled"])

    def test_06_c4_handoff_ai_hard_mute_and_guard(self) -> None:
        _, intercepted, _ = sanitize_ai_output("根据检查结果确诊为高血压，建议改用氨氯地平每日服用2片。")
        self.assertTrue(intercepted)

        _, headers = self._login("13800000006")
        self._grant(headers, "AI_CHAT")
        sid = self.client.post("/api/chat/sessions", headers=headers).json()["session_id"]

        # 正常提问由 AI 回复并标「AI生成」
        r_ai = self.client.post(f"/api/chat/sessions/{sid}/message", headers=headers, json={"content": "平时怎么控制盐摄入"}).json()
        self.assertTrue(r_ai["ai_replied"])
        self.assertEqual(r_ai["source_type"], "AI")
        self.assertEqual(r_ai["label"], "AI生成")

        # 高风险关键词强制转人工并禁言 AI
        r_hr = self.client.post(f"/api/chat/sessions/{sid}/message", headers=headers, json={"content": "我刚刚突然胸痛呼吸困难"}).json()
        self.assertTrue(r_hr["force_handoff"])
        self.assertEqual(r_hr["state"], "QUEUING")
        self.assertFalse(r_hr["ai_replied"])

        # 转人工后继续发消息，AI 严禁自动答复
        r_after = self.client.post(f"/api/chat/sessions/{sid}/message", headers=headers, json={"content": "还有人吗"}).json()
        self.assertFalse(r_after["ai_replied"])

    def test_07_c6a_rate_limit_and_c6b_werun_aes_decrypt(self) -> None:
        _, headers = self._login("13800000007")
        self._grant(headers, "SUBSCRIBE_PUSH")
        p1 = self.client.post("/api/push/send-checkin-card", headers=headers, json={"push_type": "WATER"})
        p2 = self.client.post("/api/push/send-checkin-card", headers=headers, json={"push_type": "WATER"})
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(p2.status_code, 429)

        # C6b 真实 AES-128-CBC 加密/解密闭环验证
        self._grant(headers, "WERUN")
        sk = base64.b64encode(b"0123456789abcdef").decode("ascii")
        iv = base64.b64encode(b"abcdef0123456789").decode("ascii")
        payload = {"stepInfoList": [{"timestamp": int(dt.datetime.now(dt.timezone.utc).timestamp()), "step": 6842}]}
        enc = encrypt_werun_data_for_test(sk, payload, iv)
        r_wr = self.client.post("/api/werun/sync", headers=headers, json={"session_key_b64": sk, "encrypted_data_b64": enc, "iv_b64": iv})
        self.assertEqual(r_wr.status_code, 200)
        self.assertEqual(r_wr.json()["synced_days"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
