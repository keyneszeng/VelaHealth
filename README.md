# C端健康管理小程序 & 运营管理后台（零院内数据合规版本）

完整全栈双端工程（共 50 个文件），严格对齐《C端小程序开发需求》第 5 章（5.1–5.3，含 v1.2 修订）及全部安全红线。

## 目录结构

```text
vela-health/
├── docker-compose.yml            # PostgreSQL(pgvector) + Redis + 本地 Qwen + 可选 PaddleOCR + 双服务
├── .env.example                  # 环境变量配置模板
├── requirements.txt              # Python 生产依赖
├── db/
│   └── schema.sql                # PostgreSQL + pgvector 完整表结构（30 张表，与 SQLite 1:1 对齐）
├── ai_service/                   # 独立 Python FastAPI AI/OCR 合规网关（无主库直写权）
│   ├── llm_client.py             # 本地部署 Qwen 客户端（vLLM/Ollama OpenAI-Compatible）
│   ├── ocr_client.py             # RapidOCR（CPU 默认内嵌）+ 可选 PaddleOCR + Y-X 同行聚类
│   ├── compliance_guard.py       # 敏感词/诊疗表述拦截、高风险关键词识别、模板白名单
│   ├── ingestion.py              # C1 StructIngestionService（仅提取客观指标，无诊断列）
│   └── main.py                   # /v1/ingest/report, /v1/ingest/report-image, /v1/chat/reply
├── backend/                      # 主业务后端 FastAPI
│   ├── database.py               # SQLite 运行时镜像（30 张表 + 4 角色测试账号种子）
│   ├── security.py               # HMAC-SHA256 价格签名、AES-128-CBC WeRun 解密、防暴破锁
│   ├── wechat_client.py          # 微信 jscode2session 接口封装
│   └── main.py                   # C 端 API + /api/admin/* 4 角色 RBAC + admin_audit_log
├── miniapp/                      # Taro 4 + React + TypeScript C 端用户小程序（15 页面）
│   └── src/
│       ├── components/           # AiBadge / ConsentModal / EmptyState
│       └── pages/                # login / journey / archive / report / chat / checkin / logs /
│                                 # morning / assessment / plan / mall / education / consent / family / share
├── admin-web/                    # React + TypeScript + Vite 运营与健管师工作台（4 角色 RBAC）
│   └── src/App.tsx               # 运营总览 / C2 审核 / C3 审核 / C4 接管 / S8 预警 / 审计日志
└── tests/
    └── test_hard_constraints.py  # 全链路安全红线与硬约束自动化测试
```

## 本地 OCR 说明（RapidOCR 默认 + PaddleOCR 可选）

- **默认 `OCR_MODE=local_rapidocr`**：基于 `rapidocr` + `onnxruntime` 在 CPU 上直接内嵌于 `ai_service` 容器内运行，**零公网出域、无需额外 OCR 容器**，GPU 显存全部保留给本地 **Qwen**。
- **同行聚类还原**：`ai_service/ocr_client.py` 内置 `group_lines_by_row(lines, y_tol=14.0)`，按框中心 Y 坐标聚类、X 轴从左到右排序，改善多栏化验单单元格错位。
- **低置信度复核标记**：`ai_service/main.py` 对 `confidence < 0.85` 的识别项自动写入 `low_confidence: true`，提示用户在 C1 逐项确认页重点核对。
- **可选备选 `OCR_MODE=local_paddleocr`**：如需切回独立 PaddleOCR HTTP 服务，在 `.env` 设置 `OCR_MODE=local_paddleocr` 并执行 `docker compose --profile paddle-ocr up -d`。

## 后台 4 角色 RBAC 权限分离

后台与 C 端账号域物理隔离，短有效期 Token（4 小时），敏感变更写入不可篡改 `admin_audit_log`：

| 角色 | 本地测试账号 | 权限边界 |
| :--- | :--- | :--- |
| `SUPER_ADMIN` | `super_admin` / `Admin@2026!` | 总览、预警、审计日志；**不可审批 C2/C3、不可读 C4 会话** |
| `OPS_EDITOR` | `ops_editor` / `Ops@2026!` | 维护 C2/C3 列表；**不可自审自发、不可读 C4 会话/审计日志** |
| `COMPLIANCE_REVIEWER` | `compliance_reviewer` / `Comp@2026!` | 审批 C2 上架与 C3 发布、查审计日志；**不可读 C4 会话** |
| `HEALTH_COACH` | `health_coach` / `Coach@2026!` | 查看并接管 C4 会话（`agent-reply`）、查看 S8 预警 |

> 生产部署前请务必修改上述默认密码、接入 MFA，并配置真实 `ORDER_SIGN_SECRET`。

## 快速启动与验证

```bash
# 1. 运行安全硬约束自动化测试
python3 -m unittest tests/test_hard_constraints.py -v

# 2. 启动基础服务 + 本地 Qwen（RapidOCR 已内嵌在 ai_service，无需额外容器）
docker compose --profile local-ai up -d

# 如需改用 PaddleOCR 备选服务：
# docker compose --profile local-ai --profile paddle-ocr up -d

# 3. 本地开发启动运营后台 Web 端
cd admin-web && npm install && npm run dev

# 4. 本地开发构建微信小程序
cd miniapp && npm install && npm run build:weapp
```
