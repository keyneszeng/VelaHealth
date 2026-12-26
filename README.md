# C端健康管理小程序 & 运营管理后台（零院内数据合规版本）

完整全栈双端工程（共 50 个文件），严格对齐《C端小程序开发需求》第 5 章（5.1–5.3，含 v1.2 修订）及全部安全红线。

## 目录结构

```text
vela-health/
├── docker-compose.yml            # SQLite 持久化卷 + 双服务 + 本地 Qwen + 可选 PaddleOCR
├── deploy/nginx.conf             # 单机 HTTPS 反代模板（API + 运营后台）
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

## 云服务器单机部署（SQLite 持久化卷）

当前业务后端使用 SQLite，数据库位于命名卷 `health_data` 的 `/data/health_c.db`，容器重建或升级镜像不会丢数据。OTP 冷却、防暴破锁、C4 会话锁、C6a 频控使用进程内内存存储，**仅支持单副本 backend**；如需多副本扩容，须先改造为 Redis + PostgreSQL。

1. **准备**：域名备案、云服务器（启用本地 Qwen 需 GPU 机型）、开放 80/443 端口；`.env` 中的密钥用 `openssl rand -hex 32` 生成，并配置 `WECHAT_APP_ID` / `WECHAT_APP_SECRET`。
2. **启动服务**：
   ```bash
   cp .env.example .env   # 填入真实密钥与微信凭证
   docker compose --profile local-ai up -d --build
   ```
   backend 仅绑定 `127.0.0.1:8000`，由 Nginx 统一终结 HTTPS。
3. **部署运营后台**：
   ```bash
   cd admin-web && npm install && npm run build
   sudo mkdir -p /var/www/vela-admin && sudo cp -r dist/* /var/www/vela-admin/
   ```
4. **配置 HTTPS 反代**：复制 `deploy/nginx.conf` 到 `/etc/nginx/conf.d/vela-health.conf`，替换域名与证书路径，用 certbot 申请证书并重载 Nginx。
5. **构建小程序**：构建时注入真实 HTTPS 域名，并在微信公众平台配置为服务器合法域名：
   ```bash
   cd miniapp && npm install
   TARO_APP_API_BASE_URL=https://api.your-domain.com npm run build:weapp
   ```
   运营后台域名（如 `https://admin.example.com`）需写入 `.env` 的 `CORS_ALLOW_ORIGINS`。
6. **数据备份**：定期备份命名卷，例如
   ```bash
   docker run --rm -v vela-health_health_data:/data -v "$(pwd)/backup:/backup" \
     busybox tar czf /backup/health_c-$(date +%F).tar.gz /data/health_c.db
   ```

