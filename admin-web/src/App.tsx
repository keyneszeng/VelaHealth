import { useEffect, useState } from 'react';
import { adminFetch } from './api';
import './styles.css';

type Role = 'SUPER_ADMIN' | 'OPS_EDITOR' | 'COMPLIANCE_REVIEWER' | 'HEALTH_COACH';
type Tab = 'overview' | 'prompts' | 'mall' | 'tasks' | 'edu' | 'chat' | 'alerts' | 'audit';

interface Overview {
  users: number;
  draft_packages: number;
  pending_education: number;
  pending_prompt_templates?: number;
  queuing_sessions: number;
  missed_alerts: number;
  pending_service_tasks?: number;
  bound_devices?: number;
}
interface PromptTplRow {
  id: string;
  template_code: string;
  title: string;
  scene_keywords: string[];
  context_prompt: string;
  output_template: string;
  priority: number;
  review_status: string;
  updated_at: string;
}
interface HumanServiceRule { code: string; title: string; freq: string; }
interface AiTaskRule { task_code: string; title: string; trigger: 'ON_DEVICE_SYNC' | 'MANUAL' | 'SCHEDULED'; template_code: string; instruction: string; }
interface PackageRow {
  id: string;
  title: string;
  category: string;
  description?: string;
  price_cents: number;
  valid_days: number;
  device_types?: string[];
  coach_team_id?: string;
  human_services?: HumanServiceRule[];
  ai_task_rules?: AiTaskRule[];
  review_status: string;
}
interface ServiceTaskRow {
  id: string;
  order_id: string;
  user_id: string;
  team_id: string;
  task_type: 'HUMAN' | 'AI';
  task_code: string;
  title: string;
  trigger_source: string;
  status: string;
  source_type: string;
  result_text: string | null;
  created_at: string;
}
const DEVICE_OPTIONS = [
  { code: 'BP_MONITOR', label: '智能血压计' },
  { code: 'GLUCOMETER', label: '智能血糖仪' },
  { code: 'BODY_SCALE', label: '体脂秤' },
  { code: 'ECG_PATCH', label: '心电贴' },
  { code: 'SPO2_OXIMETER', label: '血氧仪' },
  { code: 'SMART_WATCH', label: '智能手表' },
];
interface EduRow { id: string; title: string; media_type: string; category: string; review_status: string; }
interface ChatSessionRow {
  id: string;
  user_id: string;
  state: string;
  handoff_reason: string | null;
  messages: { id: string; sender_role: string; source_type: string; content: string }[];
}
interface AlertRow { id: string; user_id: string; title: string; node_type: string; missed_count: number; }
interface AuditRow {
  id: string;
  role: string;
  action: string;
  target_type: string;
  target_id: string;
  created_at: string;
}

const ROLE_LABELS: Record<Role, string> = {
  SUPER_ADMIN: '超级管理员',
  OPS_EDITOR: '运营编辑',
  COMPLIANCE_REVIEWER: '合规审核员',
  HEALTH_COACH: '人工健管师',
};

function StatusPill({ status }: { status: string }) {
  const map: Record<string, { cls: string; text: string }> = {
    PUBLISHED: { cls: 'pill-success', text: '已发布' },
    ACTIVE: { cls: 'pill-success', text: '进行中' },
    HUMAN_ACTIVE: { cls: 'pill-success', text: '人工接待' },
    AI_ACTIVE: { cls: 'pill-info', text: 'AI 接待' },
    PENDING_REVIEW: { cls: 'pill-warning', text: '待审核' },
    QUEUING: { cls: 'pill-danger', text: '排队待接管' },
    DRAFT: { cls: 'pill-neutral', text: '草稿' },
    OFFLINE: { cls: 'pill-neutral', text: '已下线' },
  };
  const meta = map[status] || { cls: 'pill-neutral', text: status };
  return (
    <span className={`pill ${meta.cls}`}>
      <span className="pill-dot" />
      {meta.text}
    </span>
  );
}

export default function App() {
  const [role, setRole] = useState<Role | null>(() => (sessionStorage.getItem('admin_role') as Role) || null);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [loginErr, setLoginErr] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  const [tab, setTab] = useState<Tab>('overview');
  const [overview, setOverview] = useState<Overview | null>(null);
  const [promptTemplates, setPromptTemplates] = useState<PromptTplRow[]>([]);
  const [packages, setPackages] = useState<PackageRow[]>([]);
  const [serviceTasks, setServiceTasks] = useState<ServiceTaskRow[]>([]);
  const [taskNote, setTaskNote] = useState<Record<string, string>>({});
  const [pkgErr, setPkgErr] = useState('');
  const [pkgForm, setPkgForm] = useState({
    title: '',
    category: '慢病管理',
    description: '',
    price_yuan: '199',
    valid_days: 90,
    coach_team_id: 'team_bp_01',
    device_types: ['BP_MONITOR'] as string[],
    hs_code: 'INTAKE_CALL',
    hs_title: '健管师入组电话随访',
    hs_freq: '入组 1 次',
    ai_code: 'DEVICE_SUMMARY',
    ai_title: '硬件读数趋势解读',
    ai_trigger: 'ON_DEVICE_SYNC' as 'ON_DEVICE_SYNC' | 'MANUAL' | 'SCHEDULED',
    ai_template: 'BP_GUIDE',
    ai_instruction: '结合用户同步的硬件数据总结趋势并给出生活方式提醒，不做疾病诊断或处方建议。',
  });
  const [edus, setEdus] = useState<EduRow[]>([]);
  const [sessions, setSessions] = useState<ChatSessionRow[]>([]);
  const [alerts, setAlerts] = useState<AlertRow[]>([]);
  const [audits, setAudits] = useState<AuditRow[]>([]);
  const [replyText, setReplyText] = useState<Record<string, string>>({});

  const [tplErr, setTplErr] = useState('');
  const [tplForm, setTplForm] = useState({
    template_code: '',
    title: '',
    scene_keywords: '',
    context_prompt: '',
    output_template: '',
    priority: 50,
  });

  const refresh = async (activeRole: Role) => {
    setRefreshing(true);
    try {
      const ov = await adminFetch<Overview>('/api/admin/overview');
      setOverview(ov);
      if (['OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'SUPER_ADMIN'].includes(activeRole)) {
        const [pkg, edu, pts] = await Promise.all([
          adminFetch<{ items: PackageRow[] }>('/api/admin/packages'),
          adminFetch<{ items: EduRow[] }>('/api/admin/education'),
          adminFetch<{ items: PromptTplRow[] }>('/api/admin/prompt-templates'),
        ]);
        setPackages(pkg.items);
        setEdus(edu.items);
        setPromptTemplates(pts.items);
      }
      if (activeRole === 'HEALTH_COACH') {
        const ch = await adminFetch<{ items: ChatSessionRow[] }>('/api/admin/chat/sessions');
        setSessions(ch.items);
      }
      if (['HEALTH_COACH', 'SUPER_ADMIN'].includes(activeRole)) {
        const al = await adminFetch<{ items: AlertRow[] }>('/api/admin/alerts');
        setAlerts(al.items);
      }
      const st = await adminFetch<{ items: ServiceTaskRow[] }>('/api/admin/service-tasks');
      setServiceTasks(st.items);
      if (['SUPER_ADMIN', 'COMPLIANCE_REVIEWER'].includes(activeRole)) {
        const au = await adminFetch<{ items: AuditRow[] }>('/api/admin/audit-logs');
        setAudits(au.items);
      }
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    if (role) void refresh(role);
  }, [role]);

  const handleLogin = async () => {
    setLoginErr('');
    try {
      const res = await adminFetch<{ token: string; role: Role }>('/api/admin/auth/login', 'POST', { username, password });
      sessionStorage.setItem('admin_token', res.token);
      sessionStorage.setItem('admin_role', res.role);
      setRole(res.role);
      setTab('overview');
    } catch (err) {
      setLoginErr((err as Error).message);
    }
  };

  const handleCreateTemplate = async () => {
    setTplErr('');
    try {
      const kws = tplForm.scene_keywords.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      await adminFetch('/api/admin/prompt-templates', 'POST', {
        template_code: tplForm.template_code.trim().toUpperCase(),
        title: tplForm.title.trim(),
        scene_keywords: kws,
        context_prompt: tplForm.context_prompt.trim(),
        output_template: tplForm.output_template.trim(),
        priority: Number(tplForm.priority) || 10,
        submit_for_review: true,
      });
      setTplForm({ template_code: '', title: '', scene_keywords: '', context_prompt: '', output_template: '', priority: 50 });
      if (role) await refresh(role);
    } catch (err) {
      setTplErr((err as Error).message);
    }
  };

  const logout = () => {
    sessionStorage.removeItem('admin_token');
    sessionStorage.removeItem('admin_role');
    setRole(null);
  };

  if (!role) {
    return (
      <div className="login-shell">
        <section className="login-hero">
          <div className="login-brand">
            <span className="login-brand-mark">+</span>
            <span>健康管理运营平台</span>
          </div>
          <div>
            <h1>零院内数据合规、<br />双人复核的运营工作台</h1>
            <p>支持本地 Qwen 上下文模版治理、C2 服务包与 C3 宣教先审后发、C4 人工健管师无缝接管与不可篡改审计留痕。</p>
            <div className="login-features">
              <div className="login-feature-item"><span className="login-feature-dot" />4 角色 RBAC 物理隔离（运营 / 合规 / 健管师 / 超管）</div>
              <div className="login-feature-item"><span className="login-feature-dot" />AI 系统安全底线置顶，严禁绕过非诊疗边界</div>
              <div className="login-feature-item"><span className="login-feature-dot" />短有效期 4h 会话、连续 5 次失败自动锁定</div>
            </div>
          </div>
          <div style={{ fontSize: 12, color: 'rgba(240,253,250,0.62)' }}>Local Qwen · RapidOCR CPU · Zero Cloud Egress</div>
        </section>

        <section className="login-panel">
          <div className="login-card">
            <h2>管理员登录</h2>
            <p className="login-sub">后台与 C 端小程序账号域物理隔离，请使用工号凭证登录。</p>
            <div style={{ marginBottom: 12 }}>
              <input className="input" placeholder="用户名" value={username} onChange={(e) => setUsername(e.target.value)} />
            </div>
            <div style={{ marginBottom: 16 }}>
              <input className="input" placeholder="密码" type="password" value={password} onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void handleLogin(); }} />
            </div>
            {loginErr ? <div className="err-banner">{loginErr}</div> : null}
            <button className="btn btn-primary btn-block" style={{ padding: '10px 14px' }} onClick={handleLogin}>安全登录</button>
          </div>
        </section>
      </div>
    );
  }

  const navItems: { key: Tab; label: string; group: string; roles: Role[] }[] = [
    { key: 'overview', label: '运营总览', group: '工作台', roles: ['SUPER_ADMIN', 'OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'HEALTH_COACH'] },
    { key: 'prompts', label: 'AI 对话模版', group: '合规治理', roles: ['OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'SUPER_ADMIN'] },
    { key: 'mall', label: 'C2 可编排服务包', group: '合规治理', roles: ['OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'SUPER_ADMIN'] },
    { key: 'tasks', label: '服务工单与硬件', group: '服务响应', roles: ['HEALTH_COACH', 'OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'SUPER_ADMIN'] },
    { key: 'edu', label: 'C3 宣教审核', group: '合规治理', roles: ['OPS_EDITOR', 'COMPLIANCE_REVIEWER', 'SUPER_ADMIN'] },
    { key: 'chat', label: 'C4 健管师工作台', group: '服务响应', roles: ['HEALTH_COACH'] },
    { key: 'alerts', label: 'S8 失访预警', group: '服务响应', roles: ['HEALTH_COACH', 'SUPER_ADMIN'] },
    { key: 'audit', label: '不可篡改审计日志', group: '安全审计', roles: ['SUPER_ADMIN', 'COMPLIANCE_REVIEWER'] },
  ];

  const visibleNav = navItems.filter((n) => n.roles.includes(role));
  const groups = Array.from(new Set(visibleNav.map((n) => n.group)));
  const activeMeta = navItems.find((n) => n.key === tab);
  const canReview = role === 'COMPLIANCE_REVIEWER';
  const canEditPrompts = role === 'OPS_EDITOR';

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <div className="sidebar-logo">+</div>
          <div>
            <div className="sidebar-title">VelaHealth</div>
            <div className="sidebar-subtitle">Health Ops Console</div>
          </div>
        </div>

        {groups.map((grp) => (
          <div key={grp} style={{ marginBottom: 12 }}>
            <div className="nav-group-label">{grp}</div>
            {visibleNav.filter((n) => n.group === grp).map((item) => (
              <button
                key={item.key}
                className={`nav-btn ${tab === item.key ? 'active' : ''}`}
                onClick={() => setTab(item.key)}
              >
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        ))}

        <div className="sidebar-footer">
          <div className="role-chip">
            <div>
              <div style={{ fontSize: 12, fontWeight: 600 }}>{ROLE_LABELS[role]}</div>
              <div className="role-chip-code">{role}</div>
            </div>
            <span className="pill pill-success" style={{ padding: '2px 7px', fontSize: 10 }}>在线</span>
          </div>
          <button className="btn btn-block" onClick={logout}>退出登录</button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-title">{activeMeta?.label}</div>
          <div className="topbar-actions">
            <span className="pill pill-info"><span className="pill-dot" />本地 Qwen + RapidOCR</span>
            <button className="btn btn-sm" onClick={() => void refresh(role)}>{refreshing ? '刷新中…' : '刷新数据'}</button>
          </div>
        </header>

        <main className="content-body">
          {tab === 'overview' && overview && (
            <>
              <div className="kpi-grid">
                {[
                  ['注册用户总数', overview.users, 'C 端独立账户域'],
                  ['待审 AI 模版', overview.pending_prompt_templates ?? 0, '需合规审核员审批发布'],
                  ['待审服务包', overview.draft_packages, '未审商品禁止下单'],
                  ['待办服务工单', overview.pending_service_tasks ?? 0, '含异常硬件升级与建档'],
                  ['已绑硬件设备', overview.bound_devices ?? 0, '血压计/血糖仪/体脂秤等'],
                  ['待审宣教内容', overview.pending_education, '未审视频拦截 CDN URL'],
                  ['排队待接管会话', overview.queuing_sessions, '高风险词强转人工'],
                  ['S8 连续失访预警', overview.missed_alerts, '连续失访 ≥ 3 次触发'],
                ].map(([label, val, hint]) => (
                  <div key={String(label)} className="kpi-card">
                    <div className="kpi-label"><span>{label}</span></div>
                    <div className="kpi-value">{val}</div>
                    <div className="kpi-hint">{hint}</div>
                  </div>
                ))}
              </div>
              <div className="panel">
                <div className="panel-header" style={{ marginBottom: 0 }}>
                  <div>
                    <h3 className="panel-title">权限隔离与运行边界</h3>
                    <p className="panel-desc">当前登录身份：{ROLE_LABELS[role]}（<span className="mono">{role}</span>）。敏感变更（审批上架、发布宣教、AI 模版上线、健管师回复）均实时写入不可篡改审计日志。</p>
                  </div>
                </div>
              </div>
            </>
          )}

          {tab === 'prompts' && (
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3 className="panel-title">AI 对话上下文与输出模版</h3>
                  <p className="panel-desc">OPS_EDITOR 创建并提交审核，COMPLIANCE_REVIEWER 审批发布后生效。系统不可变安全底线（禁诊断/处方/疗效承诺）始终置顶。</p>
                </div>
                <span className="pill pill-neutral">共 {promptTemplates.length} 条</span>
              </div>

              {canEditPrompts && (
                <div className="form-box">
                  <div style={{ fontWeight: 700, marginBottom: 10, fontSize: 13.5 }}>新增模版并提交合规审核</div>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 120px', gap: 10, marginBottom: 10 }}>
                    <input className="input mono" placeholder="编码（如 GLU_DIET_QNA）" value={tplForm.template_code} onChange={(e) => setTplForm((p) => ({ ...p, template_code: e.target.value }))} />
                    <input className="input" placeholder="模版名称" value={tplForm.title} onChange={(e) => setTplForm((p) => ({ ...p, title: e.target.value }))} />
                    <input className="input" type="number" placeholder="优先级" value={tplForm.priority} onChange={(e) => setTplForm((p) => ({ ...p, priority: Number(e.target.value) }))} />
                  </div>
                  <div style={{ marginBottom: 10 }}>
                    <input className="input" placeholder="识别关键词（逗号分隔，如：血糖, 控糖, 餐后）" value={tplForm.scene_keywords} onChange={(e) => setTplForm((p) => ({ ...p, scene_keywords: e.target.value }))} />
                  </div>
                  <div style={{ marginBottom: 10 }}>
                    <textarea className="textarea" placeholder="上下文规定（场景背景、语气与约束）" rows={2} value={tplForm.context_prompt} onChange={(e) => setTplForm((p) => ({ ...p, context_prompt: e.target.value }))} />
                  </div>
                  <div style={{ marginBottom: 12 }}>
                    <textarea className="textarea" placeholder="指定输出模版格式（如：1. 核心要点 / 2. 日常建议 / 3. 何时咨询健管师）" rows={3} value={tplForm.output_template} onChange={(e) => setTplForm((p) => ({ ...p, output_template: e.target.value }))} />
                  </div>
                  {tplErr ? <div className="err-banner">{tplErr}</div> : null}
                  <button className="btn btn-primary" onClick={handleCreateTemplate}>提交合规审核</button>
                </div>
              )}

              <table className="data-table">
                <thead>
                  <tr><th>编码</th><th>模版内容</th><th>识别关键词</th><th>优先级</th><th>状态</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {promptTemplates.map((pt) => (
                    <tr key={pt.id}>
                      <td className="mono">{pt.template_code}</td>
                      <td>
                        <div style={{ fontWeight: 600, marginBottom: 4 }}>{pt.title}</div>
                        <div style={{ fontSize: 12, color: '#475569' }}>上下文：{pt.context_prompt}</div>
                        <div style={{ fontSize: 12, color: '#0f766e', marginTop: 3, whiteSpace: 'pre-wrap' }}>输出格式：{pt.output_template}</div>
                      </td>
                      <td>{pt.scene_keywords.length ? pt.scene_keywords.join('、') : <span style={{ color: '#94a3b8' }}>默认兜底</span>}</td>
                      <td style={{ fontVariantNumeric: 'tabular-nums' }}>{pt.priority}</td>
                      <td><StatusPill status={pt.review_status} /></td>
                      <td>
                        {canReview ? (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <button className="btn btn-primary btn-sm" onClick={() => adminFetch(`/api/admin/prompt-templates/${pt.id}/review`, 'POST', { review_status: 'PUBLISHED' }).then(() => refresh(role))}>发布</button>
                            <button className="btn btn-danger-ghost btn-sm" onClick={() => adminFetch(`/api/admin/prompt-templates/${pt.id}/review`, 'POST', { review_status: 'OFFLINE' }).then(() => refresh(role))}>下线</button>
                          </div>
                        ) : <span style={{ fontSize: 12, color: '#94a3b8' }}>{canEditPrompts ? '待合规审核员发布' : '只读'}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'mall' && (
            <>
              {canEditPrompts && (
                <div className="panel" style={{ marginBottom: 16 }}>
                  <div className="panel-header">
                    <div>
                      <h3 className="panel-title">新建可编排健康管理服务包</h3>
                      <p className="panel-desc">运营人员可自主配置外部硬件设备、关联健管师服务团队与 AI 大模型执行事务，提交后由合规审核员双人复核上架。</p>
                    </div>
                  </div>
                  {pkgErr && <div style={{ color: '#b91c1c', fontSize: 12, marginBottom: 10 }}>{pkgErr}</div>}
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10, marginBottom: 10 }}>
                    <input className="form-input" placeholder="服务包名称（如：糖压共管尊享包）" value={pkgForm.title} onChange={(e) => setPkgForm({ ...pkgForm, title: e.target.value })} />
                    <input className="form-input" placeholder="价格（元）" value={pkgForm.price_yuan} onChange={(e) => setPkgForm({ ...pkgForm, price_yuan: e.target.value })} />
                    <input className="form-input" placeholder="关联健管师团队 ID" value={pkgForm.coach_team_id} onChange={(e) => setPkgForm({ ...pkgForm, coach_team_id: e.target.value })} />
                  </div>
                  <div style={{ marginBottom: 10 }}>
                    <div style={{ fontSize: 12, color: '#475569', marginBottom: 6, fontWeight: 600 }}>连接外部硬件设备</div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                      {DEVICE_OPTIONS.map((dev) => {
                        const checked = pkgForm.device_types.includes(dev.code);
                        return (
                          <label key={dev.code} style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 4, padding: '4px 10px', borderRadius: 999, border: '1px solid #cbd5e1', background: checked ? '#ccfbf1' : '#fff', cursor: 'pointer' }}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => setPkgForm({
                                ...pkgForm,
                                device_types: checked
                                  ? pkgForm.device_types.filter((d) => d !== dev.code)
                                  : [...pkgForm.device_types, dev.code],
                              })}
                            />
                            {dev.label}
                          </label>
                        );
                      })}
                    </div>
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10, marginBottom: 10 }}>
                    <input className="form-input" placeholder="人工服务编码" value={pkgForm.hs_code} onChange={(e) => setPkgForm({ ...pkgForm, hs_code: e.target.value })} />
                    <input className="form-input" placeholder="人工服务名称" value={pkgForm.hs_title} onChange={(e) => setPkgForm({ ...pkgForm, hs_title: e.target.value })} />
                    <input className="form-input" placeholder="服务频次" value={pkgForm.hs_freq} onChange={(e) => setPkgForm({ ...pkgForm, hs_freq: e.target.value })} />
                  </div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10, marginBottom: 10 }}>
                    <input className="form-input" placeholder="AI 事务名称" value={pkgForm.ai_title} onChange={(e) => setPkgForm({ ...pkgForm, ai_title: e.target.value })} />
                    <select className="form-input" value={pkgForm.ai_trigger} onChange={(e) => setPkgForm({ ...pkgForm, ai_trigger: e.target.value as 'ON_DEVICE_SYNC' | 'MANUAL' | 'SCHEDULED' })}>
                      <option value="ON_DEVICE_SYNC">硬件同步时自动触发</option>
                      <option value="MANUAL">用户/运营手动触发</option>
                      <option value="SCHEDULED">周期定时触发</option>
                    </select>
                    <input className="form-input" placeholder="关联 AI 模版编码" value={pkgForm.ai_template} onChange={(e) => setPkgForm({ ...pkgForm, ai_template: e.target.value })} />
                  </div>
                  <textarea className="form-input" rows={2} style={{ width: '100%', marginBottom: 10 }} placeholder="AI 大模型执行指令（严禁包含确诊、处方等违禁指令）" value={pkgForm.ai_instruction} onChange={(e) => setPkgForm({ ...pkgForm, ai_instruction: e.target.value })} />
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={async () => {
                      setPkgErr('');
                      try {
                        await adminFetch('/api/admin/packages', 'POST', {
                          title: pkgForm.title,
                          category: pkgForm.category,
                          description: pkgForm.description,
                          price_cents: Math.round(Number(pkgForm.price_yuan || 0) * 100),
                          valid_days: Number(pkgForm.valid_days || 90),
                          coach_team_id: pkgForm.coach_team_id,
                          device_types: pkgForm.device_types,
                          human_services: [{ code: pkgForm.hs_code, title: pkgForm.hs_title, freq: pkgForm.hs_freq }],
                          ai_task_rules: [{
                            task_code: pkgForm.ai_code,
                            title: pkgForm.ai_title,
                            trigger: pkgForm.ai_trigger,
                            template_code: pkgForm.ai_template,
                            instruction: pkgForm.ai_instruction,
                          }],
                          submit_for_review: true,
                        });
                        setPkgForm({ ...pkgForm, title: '', description: '' });
                        await refresh(role);
                      } catch (e) {
                        setPkgErr(e instanceof Error ? e.message : '创建服务包失败');
                      }
                    }}
                  >
                    创建并提交合规审核
                  </button>
                </div>
              )}

              <div className="panel">
                <div className="panel-header">
                  <div>
                    <h3 className="panel-title">C2 可编排服务包列表</h3>
                    <p className="panel-desc">服务端重算价格并 HMAC-SHA256 签名，仅合规审核员可审批上架。</p>
                  </div>
                </div>
                <table className="data-table">
                  <thead><tr><th>服务包名称</th><th>绑定硬件</th><th>关联健管师团队</th><th>人工/AI 编排</th><th>价格</th><th>状态</th><th>操作</th></tr></thead>
                  <tbody>
                    {packages.map((p) => (
                      <tr key={p.id}>
                        <td style={{ fontWeight: 600 }}>{p.title}</td>
                        <td><span style={{ fontSize: 12, color: '#475569' }}>{(p.device_types || []).join('、') || '无'}</span></td>
                        <td><span className="mono" style={{ fontSize: 12 }}>{p.coach_team_id || '-'}</span></td>
                        <td style={{ fontSize: 12 }}>人工 {(p.human_services || []).length} 项 · AI {(p.ai_task_rules || []).length} 项</td>
                        <td style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 600 }}>¥{(p.price_cents / 100).toFixed(2)}</td>
                        <td><StatusPill status={p.review_status} /></td>
                        <td>{canReview ? (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <button className="btn btn-primary btn-sm" onClick={() => adminFetch(`/api/admin/packages/${p.id}/review`, 'POST', { review_status: 'PUBLISHED' }).then(() => refresh(role))}>上架</button>
                            <button className="btn btn-danger-ghost btn-sm" onClick={() => adminFetch(`/api/admin/packages/${p.id}/review`, 'POST', { review_status: 'OFFLINE' }).then(() => refresh(role))}>下架</button>
                          </div>
                        ) : <span style={{ fontSize: 12, color: '#94a3b8' }}>只读</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {tab === 'tasks' && (
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3 className="panel-title">服务工单与硬件触发事务</h3>
                  <p className="panel-desc">健管师仅可查看与结单所属团队的人工工单；AI 大模型自动事务显式标注 AI 来源。</p>
                </div>
              </div>
              <table className="data-table">
                <thead><tr><th>类型</th><th>工单标题</th><th>触发源</th><th>所属团队</th><th>状态</th><th>结果 / 操作</th></tr></thead>
                <tbody>
                  {serviceTasks.map((t) => (
                    <tr key={t.id}>
                      <td><span className={`pill ${t.task_type === 'AI' ? 'pill-info' : 'pill-warning'}`}>{t.task_type === 'AI' ? 'AI生成' : '健管师'}</span></td>
                      <td style={{ fontWeight: 600 }}>{t.title}</td>
                      <td style={{ fontSize: 12, color: '#64748b' }}>{t.trigger_source}</td>
                      <td><span className="mono" style={{ fontSize: 12 }}>{t.team_id}</span></td>
                      <td><StatusPill status={t.status} /></td>
                      <td style={{ minWidth: 260 }}>
                        {t.status === 'DONE' ? (
                          <div style={{ fontSize: 12, color: '#334155' }}>{t.result_text}</div>
                        ) : role === 'HEALTH_COACH' && t.task_type === 'HUMAN' ? (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <input
                              className="form-input"
                              placeholder="填写人工随访/复核记录"
                              value={taskNote[t.id] || ''}
                              onChange={(e) => setTaskNote({ ...taskNote, [t.id]: e.target.value })}
                            />
                            <button
                              className="btn btn-primary btn-sm"
                              onClick={async () => {
                                await adminFetch(`/api/admin/service-tasks/${t.id}/complete`, 'POST', {
                                  result_text: taskNote[t.id] || '已完成电话随访并记录。',
                                });
                                await refresh(role);
                              }}
                            >
                              结单
                            </button>
                          </div>
                        ) : <span style={{ fontSize: 12, color: '#94a3b8' }}>待处理</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'edu' && (
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3 className="panel-title">C3 宣教审核</h3>
                  <p className="panel-desc">先审后发，未通过审核的视频接口层拦截返回 403。</p>
                </div>
              </div>
              <table className="data-table">
                <thead><tr><th>标题</th><th>媒体类型</th><th>分类</th><th>状态</th><th>操作</th></tr></thead>
                <tbody>
                  {edus.map((e) => (
                    <tr key={e.id}>
                      <td style={{ fontWeight: 600 }}>{e.title}</td>
                      <td><span className="pill pill-info">{e.media_type}</span></td>
                      <td>{e.category}</td>
                      <td><StatusPill status={e.review_status} /></td>
                      <td>{canReview ? (
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button className="btn btn-primary btn-sm" onClick={() => adminFetch(`/api/admin/education/${e.id}/review`, 'POST', { review_status: 'PUBLISHED' }).then(() => refresh(role))}>通过发布</button>
                          <button className="btn btn-sm" onClick={() => adminFetch(`/api/admin/education/${e.id}/review`, 'POST', { review_status: 'DRAFT' }).then(() => refresh(role))}>退回</button>
                        </div>
                      ) : <span style={{ fontSize: 12, color: '#94a3b8' }}>只读</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'chat' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              {sessions.length === 0 ? <div className="empty-box">暂无待处理或进行中的会话</div> : sessions.map((s) => (
                <div key={s.id} className="panel">
                  <div className="panel-header" style={{ marginBottom: 12 }}>
                    <div>
                      <h3 className="panel-title">会话 <span className="mono">{s.id.slice(0, 8)}</span></h3>
                      {s.handoff_reason ? <p className="panel-desc">转人工原因：{s.handoff_reason}</p> : null}
                    </div>
                    <StatusPill status={s.state} />
                  </div>
                  <div className="chat-thread">
                    {s.messages.map((m) => {
                      const cls = m.sender_role === 'USER' ? 'user' : m.source_type === 'AI' ? 'ai' : m.sender_role === 'HUMAN' ? 'human' : 'sys';
                      const label = m.source_type === 'AI' ? 'AI生成' : m.sender_role === 'HUMAN' ? '健管师' : m.sender_role === 'USER' ? '用户' : '系统';
                      return (
                        <div key={m.id} className={`chat-bubble ${cls}`}>
                          <div style={{ fontSize: 11, fontWeight: 700, opacity: 0.72, marginBottom: 2 }}>{label}</div>
                          <div>{m.content}</div>
                        </div>
                      );
                    })}
                  </div>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <input
                      className="input"
                      value={replyText[s.id] || ''}
                      onChange={(e) => setReplyText((prev) => ({ ...prev, [s.id]: e.target.value }))}
                      placeholder="输入健管师回复（发送后会话切换为人工接待，AI 保持静默）"
                    />
                    <button
                      className="btn btn-primary"
                      style={{ flexShrink: 0 }}
                      onClick={() => adminFetch(`/api/chat/sessions/${s.id}/agent-reply`, 'POST', { agent_id: 'coach_web_01', content: replyText[s.id] || '' }).then(() => { setReplyText((p) => ({ ...p, [s.id]: '' })); void refresh(role); })}
                    >
                      发送回复
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'alerts' && (
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3 className="panel-title">S8 连续失访预警</h3>
                  <p className="panel-desc">健康旅程节点连续失访达到 3 次时自动汇聚至此。</p>
                </div>
              </div>
              {alerts.length === 0 ? <div className="empty-box">当前无失访预警记录</div> : (
                <table className="data-table">
                  <thead><tr><th>任务节点</th><th>类型</th><th>连续失访次数</th></tr></thead>
                  <tbody>{alerts.map((a) => <tr key={a.id}><td style={{ fontWeight: 600 }}>{a.title}</td><td>{a.node_type}</td><td><span className="pill pill-danger">{a.missed_count} 次</span></td></tr>)}</tbody>
                </table>
              )}
            </div>
          )}

          {tab === 'audit' && (
            <div className="panel">
              <div className="panel-header">
                <div>
                  <h3 className="panel-title">不可篡改后台审计日志</h3>
                  <p className="panel-desc">仅支持追加写入，完整留存角色、动作与目标实体。</p>
                </div>
              </div>
              <table className="data-table">
                <thead><tr><th>时间</th><th>角色</th><th>动作</th><th>目标实体</th></tr></thead>
                <tbody>
                  {audits.map((a) => (
                    <tr key={a.id}>
                      <td className="mono">{a.created_at}</td>
                      <td><span className="pill pill-neutral">{a.role}</span></td>
                      <td className="mono" style={{ fontWeight: 600 }}>{a.action}</td>
                      <td className="mono">{a.target_type}:{a.target_id.slice(0, 12)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
