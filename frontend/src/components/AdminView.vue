<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import {
  listAuthUsers, createAuthUser, updateAuthUser, deleteAuthUser,
  listQuestionBankSubmissions, reviewQuestionBankSubmission,
  listAdminGraphShares, reviewAdminGraphShare,
} from '../api'

const props = defineProps({ user: { type: Object, default: null } })
const emit = defineEmits(['cancel-own'])
const isSuperAdmin = computed(() => props.user?.is_super_admin === true)
const selfId = computed(() => props.user?.id || '')

const active = ref('users')
const loading = ref(false)
const error = ref('')
const notice = ref('')

const users = ref([])
const submissions = ref([])
const shares = ref([])
const subFilter = ref('pending')
const shareFilter = ref('pending')
const subNotes = reactive({})
const shareNotes = reactive({})
const reviewing = ref('')
const roleBusy = ref('')

const newUser = reactive({ username: '', password: '', display_name: '', role: 'user' })
const pwTarget = ref(null)
const pwValue = ref('')
const pwError = ref('')

const pendingSubs = computed(() => submissions.value.filter((s) => s.status === 'pending').length)
const pendingShares = computed(() => shares.value.filter((s) => s.share_status === 'pending').length)

function canResetPassword(u) {
  if (u.role === 'admin' && u.id !== selfId.value) return isSuperAdmin.value
  return true
}

function canDeleteUser(u) {
  if (u.is_super_admin || u.id === selfId.value) return false
  if (u.role === 'admin') return isSuperAdmin.value
  return true
}

function errMsg(e) {
  return e?.response?.data?.detail || e?.message || '请求失败'
}
function flash(text) {
  notice.value = text
  error.value = ''
  setTimeout(() => { if (notice.value === text) notice.value = '' }, 4000)
}
function fail(e) {
  error.value = errMsg(e)
  notice.value = ''
}

async function loadUsers() {
  try { users.value = (await listAuthUsers()).data.users || [] } catch (e) { fail(e) }
}
async function loadSubmissions() {
  try { submissions.value = (await listQuestionBankSubmissions({ status: subFilter.value === 'all' ? undefined : subFilter.value })).data.submissions || [] } catch (e) { fail(e) }
}
async function loadShares() {
  try { shares.value = (await listAdminGraphShares(shareFilter.value === 'all' ? 'all' : shareFilter.value)).data.shares || [] } catch (e) { fail(e) }
}

async function switchPanel(name) {
  active.value = name
  error.value = ''
  notice.value = ''
  loading.value = true
  try {
    if (name === 'users') await loadUsers()
    else if (name === 'submissions') await loadSubmissions()
    else await loadShares()
  } finally { loading.value = false }
}

async function refreshAll() {
  loading.value = true
  try { await Promise.all([loadUsers(), loadSubmissions(), loadShares()]) } finally { loading.value = false }
}

async function createUser() {
  error.value = ''
  if (!newUser.username.trim() || !newUser.password) { fail('请填写用户名和初始密码'); return }
  if (newUser.role === 'admin' && !isSuperAdmin.value) { fail('只有超级管理员（初始管理员）可以创建管理员账号'); return }
  const creatingRole = newUser.role
  try {
    const r = await createAuthUser({ ...newUser, username: newUser.username.trim(), display_name: newUser.display_name.trim() })
    users.value = r.data.users || []
    newUser.username = ''; newUser.password = ''; newUser.display_name = ''; newUser.role = 'user'
    flash(creatingRole === 'admin' ? '已创建管理员账号' : '已创建用户')
  } catch (e) { fail(e) }
}

async function patchUser(u, payload, okText) {
  roleBusy.value = u.id
  error.value = ''
  try {
    const r = await updateAuthUser(u.id, payload)
    users.value = r.data.users || []
    flash(okText)
  } catch (e) { fail(e) } finally { roleBusy.value = '' }
}

async function removeUser(u) {
  if (!window.confirm(`确定删除用户「${u.username}」吗？此操作不可恢复；若该用户仍拥有图谱目录，需先处理其图谱。`)) return
  try {
    const r = await deleteAuthUser(u.id)
    users.value = r.data.users || []
    flash(`已删除用户「${u.username}」`)
  } catch (e) { fail(e) }
}

function openResetPassword(u) {
  pwTarget.value = u
  pwValue.value = ''
  pwError.value = ''
}
async function doResetPassword() {
  if (!pwTarget.value) return
  if ((pwValue.value || '').length < 6) { pwError.value = '新密码至少需要 6 位'; return }
  try {
    const r = await updateAuthUser(pwTarget.value.id, { password: pwValue.value })
    users.value = r.data.users || []
    pwTarget.value = null
    flash('密码已重置')
  } catch (e) { pwError.value = errMsg(e) }
}

function subStatusLabel(s) {
  return { pending: '待审核', approved: '已通过', rejected: '已驳回' }[s] || s
}
function shareStatusLabel(s) {
  return { pending: '待审核', approved: '已共享', rejected: '已驳回', private: '私有' }[s] || s
}

async function reviewSub(sub, action) {
  reviewing.value = sub.id
  error.value = ''
  try {
    await reviewQuestionBankSubmission(sub.id, { action, note: subNotes[sub.id] || '' })
    flash(action === 'approve' ? '已通过，题目已进入题库（可在题库页查看/编辑）' : '已驳回该题目申请')
    await loadSubmissions()
  } catch (e) { fail(e) } finally { reviewing.value = '' }
}

async function reviewShare(item, action) {
  reviewing.value = item.id
  error.value = ''
  try {
    await reviewAdminGraphShare(item.id, { action, note: shareNotes[item.id] || '' })
    flash(action === 'approve' ? '已通过共享申请，所有用户现在可查看该图谱' : '已驳回该共享申请')
    await loadShares()
  } catch (e) { fail(e) } finally { reviewing.value = '' }
}

onMounted(refreshAll)
</script>

<template>
  <div class="admin-view">
    <div class="admin-hero">
      <div>
        <h2>系统管理</h2>
        <p>管理账号与权限、审核用户提交的题目与共享图谱。</p>
      </div>
      <button class="btn small" :disabled="loading" @click="refreshAll">{{ loading ? '加载中…' : '↻ 刷新数据' }}</button>
    </div>
    <div class="admin-tabs">
      <button :class="{ active: active === 'users' }" @click="switchPanel('users')">用户管理 <span>{{ users.length }}</span></button>
      <button :class="{ active: active === 'submissions' }" @click="switchPanel('submissions')">题目审核 <span v-if="pendingSubs" class="hot">{{ pendingSubs }}</span></button>
      <button :class="{ active: active === 'shares' }" @click="switchPanel('shares')">共享图谱审核 <span v-if="pendingShares" class="hot">{{ pendingShares }}</span></button>
    </div>
    <div v-if="notice" class="admin-notice ok">{{ notice }}</div>
    <div v-if="error" class="admin-notice err">{{ error }}</div>

    <!-- 用户管理 -->
    <section v-if="active === 'users'" class="admin-panel">
      <div class="panel-head">
        <div>
          <h3>账号列表</h3>
          <p>初始管理员是唯一的超级管理员，可创建管理员或普通用户账号。管理员账号不可转为普通用户，也不可停用；管理员可自行「注销账号」，或由超级管理员删除。普通用户可由管理员停用/启用、重置密码或删除。</p>
        </div>
      </div>
      <div class="create-user-row">
        <input v-model="newUser.username" type="text" placeholder="新用户名（2~24 位）" maxlength="24" />
        <input v-model="newUser.display_name" type="text" placeholder="显示名称（可选）" maxlength="30" />
        <input v-model="newUser.password" type="password" placeholder="初始密码（≥6 位）" maxlength="128" />
        <select v-model="newUser.role">
          <option value="user">普通用户</option>
          <option v-if="isSuperAdmin" value="admin">管理员</option>
        </select>
        <button class="btn primary small" @click="createUser">＋ 创建账号</button>
      </div>
      <div class="admin-table-wrap">
        <table class="admin-table">
          <thead><tr><th>用户名</th><th>显示名称</th><th>角色</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="u in users" :key="u.id">
              <td><b>{{ u.username }}</b></td>
              <td>{{ u.display_name }}</td>
              <td><span class="pill" :class="u.role === 'admin' ? 'purple' : 'blue'">{{ u.role_label }}</span></td>
              <td><span class="pill" :class="u.active ? 'green' : 'gray'">{{ u.active ? '启用' : '已停用' }}</span></td>
              <td class="muted">{{ u.created_at }}</td>
              <td class="row-actions">
                <template v-if="u.role === 'admin'">
                  <button v-if="canResetPassword(u)" class="mini" @click="openResetPassword(u)">重置密码</button>
                  <button v-if="u.id === selfId && !u.is_super_admin" class="mini" @click="emit('cancel-own')">注销账号</button>
                  <button v-if="canDeleteUser(u)" class="mini" @click="removeUser(u)">删除</button>
                  <span v-if="u.is_super_admin && u.id !== selfId" class="muted">仅超级管理员本人可管理</span>
                </template>
                <template v-else>
                  <button class="mini" :disabled="roleBusy === u.id" @click="patchUser(u, { active: !u.active }, u.active ? '账号已停用' : '账号已启用')">{{ u.active ? '停用' : '启用' }}</button>
                  <button class="mini" @click="openResetPassword(u)">重置密码</button>
                  <button class="mini" @click="removeUser(u)">删除</button>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 题目提交审核 -->
    <section v-if="active === 'submissions'" class="admin-panel">
      <div class="panel-head">
        <div><h3>题目提交审核</h3><p>普通用户提交的题目需管理员通过后才会进入公共题库。可直接查看题干、选项、答案与解析。</p></div>
        <select v-model="subFilter" class="filter-select" @change="loadSubmissions()">
          <option value="pending">待审核</option><option value="all">全部申请</option><option value="approved">已通过</option><option value="rejected">已驳回</option>
        </select>
      </div>
      <div v-if="loading" class="empty-line">加载中…</div>
      <div v-else-if="!submissions.length" class="empty-line">暂无相关题目申请</div>
      <div v-else class="review-list">
        <article v-for="s in submissions" :key="s.id" class="review-card">
          <div class="review-head">
            <div class="review-title">
              <span class="pill" :class="'st-' + s.status">{{ subStatusLabel(s.status) }}</span>
              <strong>{{ s.part_name }} · 第 {{ s.chapter_key }} 章 {{ s.chapter_title || '未填写章节名' }} · #{{ s.id.replace('sub_', '').slice(-6) }}</strong>
            </div>
            <div class="review-meta">提交人：{{ s.display_name || s.username }}（{{ s.username }}） · {{ s.submitted_at }}</div>
          </div>
          <div class="sub-stem">{{ s.stem }}</div>
          <div class="sub-options">
            <div v-for="(o, oi) in s.options" :key="oi" class="sub-option" :class="{ correct: ['A', 'B', 'C', 'D'][oi] === s.answer }">
              <b>{{ ['A', 'B', 'C', 'D'][oi] }}</b> {{ o }} <span v-if="['A', 'B', 'C', 'D'][oi] === s.answer" class="ans-tag">正确答案</span>
            </div>
          </div>
          <div class="sub-exp"><span>解析</span>{{ s.explanation }}</div>
          <div v-if="s.review_note" class="review-note">审核备注：{{ s.review_note }}（{{ s.reviewed_by }} · {{ s.reviewed_at }}）</div>
          <div v-if="s.status === 'pending'" class="review-actions">
            <input v-model="subNotes[s.id]" type="text" maxlength="300" placeholder="审核备注（可选）" />
            <button class="btn small approve" :disabled="reviewing === s.id" @click="reviewSub(s, 'approve')">✓ 通过并入库</button>
            <button class="btn small reject" :disabled="reviewing === s.id" @click="reviewSub(s, 'reject')">✕ 驳回</button>
          </div>
          <div v-else-if="s.status === 'approved' && s.question_id" class="review-meta">已入库题号：{{ s.question_id }}</div>
        </article>
      </div>
    </section>

    <!-- 共享图谱审核 -->
    <section v-if="active === 'shares'" class="admin-panel">
      <div class="panel-head">
        <div><h3>共享图谱审核</h3><p>用户创建的私有图谱提交共享后，由管理员审核通过，其他用户才可查看（只读，不能修改）。</p></div>
        <select v-model="shareFilter" class="filter-select" @change="loadShares()">
          <option value="pending">待审核</option><option value="all">全部申请</option><option value="approved">已共享</option><option value="rejected">已驳回</option>
        </select>
      </div>
      <div v-if="loading" class="empty-line">加载中…</div>
      <div v-else-if="!shares.length" class="empty-line">暂无相关共享图谱申请</div>
      <div v-else class="review-list">
        <article v-for="item in shares" :key="item.id" class="review-card">
          <div class="review-head">
            <div class="review-title">
              <span class="pill" :class="'st-' + (item.share_status === 'approved' ? 'approved' : item.share_status === 'rejected' ? 'rejected' : 'pending')">{{ shareStatusLabel(item.share_status) }}</span>
              <strong>{{ item.name }}</strong>
            </div>
            <div class="review-meta">创建者：{{ item.owner_display_name || item.owner_username }}（{{ item.owner_username }}） · {{ item.node_count }} 个知识点 · {{ item.edge_count }} 条关系 · 提交时间 {{ item.share_submitted_at || item.created_at }}</div>
          </div>
          <div class="share-preview">
            <span v-for="(n, i) in item.node_names" :key="i" class="node-chip">{{ n }}</span>
            <span v-if="item.node_count > item.node_names.length" class="more-chip">等共 {{ item.node_count }} 个知识点</span>
            <span v-if="!item.node_names.length" class="muted">（暂无知识点）</span>
          </div>
          <div v-if="item.share_note" class="review-note">审核备注：{{ item.share_note }}（{{ item.share_reviewed_by }} · {{ item.share_reviewed_at }}）</div>
          <div v-if="item.share_status === 'pending'" class="review-actions">
            <input v-model="shareNotes[item.id]" type="text" maxlength="300" placeholder="审核备注（可选）" />
            <button class="btn small approve" :disabled="reviewing === item.id" @click="reviewShare(item, 'approve')">✓ 通过共享</button>
            <button class="btn small reject" :disabled="reviewing === item.id" @click="reviewShare(item, 'reject')">✕ 驳回</button>
          </div>
        </article>
      </div>
    </section>

    <!-- 重置用户密码 -->
    <div v-if="pwTarget" class="admin-overlay" @click.self="pwTarget = null">
      <div class="admin-modal">
        <h3>重置密码</h3>
        <p>为用户「{{ pwTarget.username }}」设置新的登录密码（至少 6 位）。</p>
        <input v-model="pwValue" class="modal-input" type="password" maxlength="128" placeholder="新密码" @keyup.enter="doResetPassword" />
        <div v-if="pwError" class="modal-err">{{ pwError }}</div>
        <div class="modal-actions">
          <button class="btn small" @click="pwTarget = null">取消</button>
          <button class="btn primary small" @click="doResetPassword">确认重置</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.admin-view { flex: 1; min-height: 0; overflow-y: auto; padding: 22px 26px 40px; box-sizing: border-box; }
.admin-hero { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; margin-bottom: 14px; }
.admin-hero h2 { margin: 0 0 5px; font-size: 22px; color: #0f172a; }
.admin-hero p { margin: 0; font-size: 13px; color: #64748b; }
.admin-tabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }
.admin-tabs button { height: 38px; border: 1px solid #dbe3ee; border-radius: 11px; background: #fff; color: #475569; padding: 0 16px; font-size: 13px; font-weight: 600; cursor: pointer; font-family: inherit; display: inline-flex; align-items: center; gap: 7px; }
.admin-tabs button.active { background: #2563eb; border-color: #2563eb; color: #fff; box-shadow: 0 6px 16px rgba(37, 99, 235, 0.22); }
.admin-tabs button span { font-size: 11px; background: rgba(148, 163, 184, 0.18); padding: 1px 7px; border-radius: 999px; }
.admin-tabs button.active span { background: rgba(255, 255, 255, 0.22); }
.admin-tabs button span.hot { background: #fee2e2; color: #b91c1c; }
.admin-notice { margin-bottom: 12px; padding: 10px 13px; border-radius: 10px; font-size: 12.5px; line-height: 1.6; }
.admin-notice.ok { background: #ecfdf5; border: 1px solid #a7f3d0; color: #047857; }
.admin-notice.err { background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; }
.admin-panel { background: #fff; border: 1px solid #e6eaf1; border-radius: 16px; padding: 18px 20px 20px; box-shadow: 0 4px 16px rgba(15, 23, 42, 0.04); }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; flex-wrap: wrap; margin-bottom: 13px; }
.panel-head h3 { margin: 0 0 4px; font-size: 16px; color: #0f172a; }
.panel-head p { margin: 0; font-size: 12px; color: #64748b; }
.filter-select { height: 32px; border: 1px solid #dbe3ee; border-radius: 8px; padding: 0 7px; background: #fff; color: #334155; font-family: inherit; font-size: 12px; }
.create-user-row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; padding: 10px 12px; border-radius: 11px; background: #f8fafc; border: 1px solid #e8edf4; }
.create-user-row input, .create-user-row select { height: 33px; box-sizing: border-box; border: 1px solid #dbe3ee; border-radius: 8px; padding: 0 9px; background: #fff; font-family: inherit; font-size: 12.5px; color: #1e293b; }
.create-user-row input { min-width: 140px; flex: 1; }
.admin-table-wrap { overflow-x: auto; }
.admin-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.admin-table th { text-align: left; padding: 9px 10px; color: #64748b; font-weight: 600; background: #f8fafc; border-bottom: 1px solid #e8edf4; white-space: nowrap; }
.admin-table td { padding: 9px 10px; color: #334155; border-bottom: 1px solid #f1f5f9; vertical-align: middle; }
.admin-table tr:last-child td { border-bottom: 0; }
.muted { color: #94a3b8; font-size: 11.5px; }
.pill { display: inline-flex; align-items: center; padding: 2px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap; }
.pill.blue { background: #eff6ff; color: #1d4ed8; } .pill.purple { background: #f5f3ff; color: #6d28d9; } .pill.green { background: #ecfdf5; color: #047857; } .pill.gray { background: #f1f5f9; color: #64748b; }
.pill.st-pending { background: #fffbeb; color: #b45309; border: 1px solid #fde68a; }
.pill.st-approved { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.pill.st-rejected { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.row-actions { display: flex; flex-wrap: wrap; gap: 5px; }
.mini { border: 1px solid #dbe3ee; background: #fff; color: #475569; border-radius: 6px; padding: 3px 8px; font-family: inherit; font-size: 11px; cursor: pointer; white-space: nowrap; }
.mini:hover:not(:disabled) { border-color: #93c5fd; color: #1d4ed8; background: #eff6ff; }
.mini:disabled { opacity: 0.45; cursor: not-allowed; }
.review-list { display: flex; flex-direction: column; gap: 11px; }
.review-card { border: 1px solid #e6eaf1; border-radius: 12px; padding: 12px 14px; background: #fbfcfe; }
.review-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.review-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; color: #1e293b; }
.review-meta { font-size: 11.5px; color: #64748b; line-height: 1.6; }
.sub-stem { font-size: 13px; font-weight: 600; color: #1e293b; line-height: 1.75; margin-bottom: 7px; white-space: pre-wrap; }
.sub-options { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.sub-option { font-size: 12.5px; color: #475569; line-height: 1.65; padding: 4px 8px; border-radius: 7px; background: #fff; border: 1px solid #edf1f6; }
.sub-option b { margin-right: 4px; color: #64748b; }
.sub-option.correct { background: #f0fdf4; border-color: #86efac; color: #166534; }
.sub-option.correct b { color: #15803d; }
.ans-tag { margin-left: 6px; font-size: 10.5px; background: #16a34a; color: #fff; padding: 1px 6px; border-radius: 999px; }
.sub-exp { font-size: 12.5px; line-height: 1.75; color: #475569; background: #f8fafc; border-radius: 8px; padding: 8px 10px; white-space: pre-wrap; }
.sub-exp span { display: inline-block; margin-right: 7px; font-size: 11px; font-weight: 700; color: #1d4ed8; }
.review-note { margin-top: 8px; padding: 7px 9px; font-size: 12px; color: #78350f; background: #fffbeb; border-radius: 7px; line-height: 1.65; }
.review-actions { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin-top: 10px; }
.review-actions input { flex: 1; min-width: 180px; height: 32px; box-sizing: border-box; border: 1px solid #dbe3ee; border-radius: 8px; padding: 0 9px; font-family: inherit; font-size: 12px; background: #fff; }
.btn.small { height: 32px; padding: 0 12px; font-size: 12px; border-radius: 8px; border: 1px solid #dbe3ee; background: #fff; color: #475569; cursor: pointer; font-family: inherit; }
.btn.small:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.small.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.btn.small.approve { background: #ecfdf5; border-color: #6ee7b7; color: #047857; font-weight: 600; }
.btn.small.reject { background: #fef2f2; border-color: #fecaca; color: #b91c1c; }
.share-preview { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.node-chip { font-size: 11.5px; background: #eff6ff; color: #1d4ed8; border-radius: 999px; padding: 3px 9px; }
.more-chip { font-size: 11.5px; color: #64748b; }
.empty-line { padding: 26px 10px; text-align: center; font-size: 13px; color: #94a3b8; }
.admin-overlay { position: fixed; inset: 0; z-index: 100; background: rgba(15, 23, 42, 0.4); display: flex; align-items: center; justify-content: center; padding: 20px; }
.admin-modal { width: 380px; max-width: 100%; background: #fff; border-radius: 15px; padding: 20px 22px; box-shadow: 0 20px 55px rgba(15, 23, 42, 0.25); }
.admin-modal h3 { margin: 0 0 8px; font-size: 17px; color: #0f172a; }
.admin-modal p { margin: 0 0 12px; font-size: 12.5px; color: #64748b; line-height: 1.7; }
.modal-input { width: 100%; height: 38px; box-sizing: border-box; border: 1px solid #dbe3ee; border-radius: 9px; padding: 0 10px; font-family: inherit; font-size: 13px; outline: none; }
.modal-input:focus { border-color: #60a5fa; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.modal-err { margin-top: 8px; font-size: 12px; color: #b91c1c; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 15px; }
@media (max-width: 720px) {
  .admin-view { padding: 14px 12px 30px; }
  .admin-panel { padding: 14px 12px; }
}
</style>
