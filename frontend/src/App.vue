<script setup>
import { ref, reactive, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import {
  health, askStream, upload, getAuthMe, logoutAccount, changeOwnPassword, cancelOwnAccount,
} from './api'
import AuthView from './components/AuthView.vue'
import AdminView from './components/AdminView.vue'
import GraphView from './components/GraphView.vue'
import ExamView from './components/ExamView.vue'
import QuestionBankView from './components/QuestionBankView.vue'

const tab = ref('chat') // 'chat' | 'graph' | 'bank' | 'exam' | 'admin'
const sidebarOpen = ref(false)
const currentUser = ref(null)
const authLoading = ref(true)
const isAdmin = computed(() => currentUser.value?.role === 'admin')
const userInitial = computed(() => (currentUser.value?.display_name || currentUser.value?.username || 'U').slice(0, 1).toUpperCase())
const pwdModal = ref(false)
const pwdError = ref('')
const pwdBusy = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
const canCancelOwn = computed(() => currentUser.value?.role === 'admin' && !currentUser.value?.is_super_admin)
const pageTitle = computed(() => ({
  chat: '对话', graph: '知识图谱', bank: '题目仓库', exam: '模拟考试', admin: '系统管理',
}[tab.value] || '对话'))
const cancelModal = ref(false)
const cancelPassword = ref('')
const cancelError = ref('')
const cancelBusy = ref(false)

const messages = ref([]) // { id, role: 'user'|'assistant'|'system'|'typing', content, sources?, time }
const input = ref('')
const uploading = ref(false)
const connected = ref(null) // null=检测中, true, false
const chatEl = ref(null)
const fileInput = ref(null)

let msgId = 0

function selectTab(next) {
  tab.value = next
  sidebarOpen.value = false
}

watch(tab, () => { sidebarOpen.value = false })

function now() {
  return new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

async function scrollToBottom() {
  await nextTick()
  if (chatEl.value) chatEl.value.scrollTop = chatEl.value.scrollHeight
}

function push(role, content, extra = {}) {
  messages.value.push({
    id: ++msgId,
    role,
    content,
    sources: extra.sources || [],
    time: now(),
  })
  scrollToBottom()
}

async function checkHealth() {
  try {
    const r = await health()
    connected.value = r.data.status === 'ok'
    push('system', connected.value ? '已连接到后端，上传资料后即可提问' : '后端状态异常')
  } catch (e) {
    connected.value = false
    push('system', '无法连接后端，请确认「启动后端.cmd」已运行')
  }
}

function triggerUpload() {
  fileInput.value && fileInput.value.click()
}

async function onUpload(ev) {
  const f = ev.target.files[0]
  ev.target.value = ''
  if (!f) return
  uploading.value = true
  push('system', `⏳ 正在上传「${f.name}」…`)
  try {
    const r = await upload(f)
    messages.value[messages.value.length - 1].content = `📄 已上传「${r.data.filename}」，拆分为 ${r.data.chunks} 个片段`
  } catch (e) {
    messages.value[messages.value.length - 1].content = `⚠️ 上传失败：${e.response?.data?.detail || e.message}`
  } finally {
    uploading.value = false
    scrollToBottom()
  }
}

async function send() {
  const q = input.value.trim()
  if (!q || uploading.value) return
  push('user', q)
  input.value = ''
  autoReset()
  const idx = messages.value.length
  messages.value.push({ id: ++msgId, role: 'assistant', content: '', sources: [], time: now(), streaming: true })
  const msg = () => messages.value[idx]
  await scrollToBottom()
  try {
    await askStream(q, {
      onSources: (sources) => { msg().sources = sources },
      onToken: (token) => { msg().content += token; scrollToBottom() },
      onDone: () => { msg().streaming = false; scrollToBottom() },
    })
  } catch (e) {
    msg().streaming = false
    if (!msg().content) msg().content = `⚠️ 请求失败：${e.message}`
    else msg().content += `\n\n⚠️ 中断：${e.message}`
    scrollToBottom()
  }
}

function autoReset() {
  const el = document.querySelector('.input-area textarea')
  if (el) {
    el.style.height = 'auto'
  }
}

function autoResize(e) {
  const el = e.target
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 120) + 'px'
}

function onKeydown(e) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    send()
  }
}

function clearChat() {
  messages.value = []
}

// 从知识图谱详情面板发起提问：切回对话页并发送
function askAbout(question) {
  tab.value = 'chat'
  nextTick(() => {
    input.value = question
    autoReset()
    send()
  })
}

async function loadAuth() {
  try {
    const r = await getAuthMe()
    currentUser.value = r.data.user || null
    if (!currentUser.value) localStorage.removeItem('llm_auth_token')
  } catch (e) {
    currentUser.value = null
  } finally {
    authLoading.value = false
  }
}

function onAuthenticated(user) {
  currentUser.value = user
  tab.value = 'chat'
  messages.value = []
  push('system', `已登录为「${user.display_name}」（${user.role_label}）`)
}

async function doLogout() {
  try { await logoutAccount() } catch (e) { /* ignore */ }
  localStorage.removeItem('llm_auth_token')
  currentUser.value = null
  tab.value = 'chat'
  messages.value = []
  pwdModal.value = false
}

function handleAuthExpired() {
  if (!currentUser.value) return
  localStorage.removeItem('llm_auth_token')
  currentUser.value = null
  tab.value = 'chat'
  messages.value = []
}

function openPwdModal() {
  pwdForm.old_password = ''
  pwdForm.new_password = ''
  pwdForm.confirm = ''
  pwdError.value = ''
  pwdModal.value = true
}

async function saveOwnPassword() {
  if (pwdBusy.value) return
  pwdError.value = ''
  if (!pwdForm.old_password) { pwdError.value = '请输入当前密码'; return }
  if (pwdForm.new_password.length < 6) { pwdError.value = '新密码至少需要 6 位'; return }
  if (pwdForm.new_password !== pwdForm.confirm) { pwdError.value = '两次输入的新密码不一致'; return }
  pwdBusy.value = true
  try {
    await changeOwnPassword(pwdForm.old_password, pwdForm.new_password)
    pwdModal.value = false
    push('system', '登录密码已修改')
  } catch (e) {
    pwdError.value = e.response?.data?.detail || e.message || '修改失败'
  } finally {
    pwdBusy.value = false
  }
}

function openCancelModal() {
  cancelPassword.value = ''
  cancelError.value = ''
  cancelModal.value = true
}

async function doCancelOwnAccount() {
  if (cancelBusy.value) return
  cancelError.value = ''
  if (!cancelPassword.value) { cancelError.value = '请输入当前密码以确认注销'; return }
  cancelBusy.value = true
  try {
    await cancelOwnAccount(cancelPassword.value)
    cancelModal.value = false
    localStorage.removeItem('llm_auth_token')
    currentUser.value = null
    tab.value = 'chat'
    messages.value = []
    pwdModal.value = false
  } catch (e) {
    cancelError.value = e.response?.data?.detail || e.message || '注销失败'
  } finally {
    cancelBusy.value = false
  }
}

onMounted(async () => {
  window.addEventListener('llm-auth-expired', handleAuthExpired)
  await Promise.all([loadAuth(), checkHealth()])
})
onBeforeUnmount(() => window.removeEventListener('llm-auth-expired', handleAuthExpired))
</script>

<template>
  <div v-if="authLoading" class="auth-boot">
    <span class="auth-boot-spinner"></span>
    正在检查登录状态…
  </div>
  <AuthView
    v-else-if="!currentUser"
    @authenticated="onAuthenticated"
  />
  <div v-else class="app" :class="{ 'sidebar-open': sidebarOpen }">
    <div v-if="sidebarOpen" class="sidebar-backdrop" @click="sidebarOpen = false"></div>
    <aside class="sidebar">
      <div class="brand">
        <span class="logo">AI</span>
        <div class="brand-text">
          <b>LLM 学习助手</b>
          <small>Learning Workspace</small>
        </div>
      </div>

      <div class="side-section">工作台</div>
      <nav class="tabs side-nav" aria-label="主导航">
        <button class="tab side-tab" :class="{ active: tab === 'chat' }" @click="selectTab('chat')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8M8 13h5"/></svg>
          <span>对话</span>
        </button>
        <button class="tab side-tab" :class="{ active: tab === 'graph' }" @click="selectTab('graph')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="2.6"/><circle cx="6" cy="12" r="2.6"/><circle cx="18" cy="19" r="2.6"/><path d="m8.4 10.8 7.2-4.5M8.4 13.2l7.2 4.5"/></svg>
          <span>知识图谱</span>
        </button>
        <button class="tab side-tab" :class="{ active: tab === 'bank' }" @click="selectTab('bank')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><path d="M8 7h8M8 11h6"/></svg>
          <span>题目仓库</span>
        </button>
        <button class="tab side-tab" :class="{ active: tab === 'exam' }" @click="selectTab('exam')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 11l2 2 4-4M9 17h6"/></svg>
          <span>模拟考试</span>
        </button>
        <button v-if="isAdmin" class="tab side-tab" :class="{ active: tab === 'admin' }" @click="selectTab('admin')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></svg>
          <span>系统管理</span>
        </button>
      </nav>

      <div class="side-spacer"></div>

      <div class="side-footer">
        <div class="side-section">当前账号</div>
        <div class="user-chip" :title="`${currentUser.username} · ${currentUser.role_label}`">
          <span class="user-ava">{{ userInitial }}</span>
          <span class="user-meta">
            <b>{{ currentUser.display_name }}</b>
            <small>{{ currentUser.role_label }}</small>
          </span>
        </div>
        <div class="side-utils">
          <button class="ghost side-util" @click="openPwdModal">修改密码</button>
          <button v-if="canCancelOwn" class="ghost side-util cancel-account-btn" title="注销当前管理员账号（停用并退出登录）" @click="openCancelModal">注销账号</button>
          <button class="ghost side-util" @click="doLogout">退出登录</button>
        </div>
      </div>
    </aside>

    <div class="main-col">
      <header class="topbar">
        <div class="topbar-left">
          <button class="sidebar-toggle" aria-label="打开导航" @click="sidebarOpen = true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
          </button>
          <div class="page-heading">
            <span class="page-kicker">LLM 学习助手</span>
            <h1 class="page-title">{{ pageTitle }}</h1>
          </div>
        </div>
        <div class="topbar-right">
          <span class="status" :class="{ on: connected === true, off: connected === false }">
            <i class="dot"></i>{{ connected === true ? '在线' : connected === false ? '离线' : '连接中' }}
          </span>
          <button v-if="tab === 'chat'" class="ghost topbar-clear" @click="clearChat">清空对话</button>
        </div>
      </header>

    <main v-show="tab === 'chat'" ref="chatEl" class="chat">
      <template v-for="m in messages" :key="m.id">
        <div v-if="m.role === 'system'" class="sys">{{ m.content }}</div>

        <div v-else-if="m.role === 'user'" class="row me">
          <div class="bubble user">
            <div class="text">{{ m.content }}</div>
          </div>
          <div class="avatar user-av">我</div>
        </div>

        <div v-else-if="m.role === 'assistant'" class="row ai">
          <div class="avatar ai-av">AI</div>
          <div class="bubble ai">
            <div v-if="m.streaming && !m.content" class="typing">
              <span class="dot"></span><span class="dot"></span><span class="dot"></span>
            </div>
            <template v-else>
              <div class="text">{{ m.content }}</div>
              <div v-if="m.sources && m.sources.length" class="sources">
                <span class="src-label">引用</span>
                <span v-for="(s, i) in m.sources" :key="i" class="src-chip">
                  {{ s.source }} · 片段{{ s.chunk }} · {{ s.score }}
                </span>
              </div>
            </template>
          </div>
        </div>
      </template>
    </main>

    <GraphView v-if="tab === 'graph'" :user="currentUser" @ask="askAbout" />
    <QuestionBankView v-if="tab === 'bank'" :user="currentUser" />
    <ExamView v-if="tab === 'exam'" />
    <AdminView v-if="tab === 'admin' && isAdmin" :user="currentUser" @cancel-own="openCancelModal" />

    <footer v-show="tab === 'chat'" class="inputbar">
      <button class="icon-btn" title="上传课程资料（PDF / Word / PPT / TXT / MD）" :disabled="uploading" @click="triggerUpload">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>
      </button>
      <input ref="fileInput" type="file" accept=".pdf,.docx,.pptx,.txt,.md,.markdown" hidden @change="onUpload" />
      <div class="input-area">
        <textarea
          v-model="input"
          rows="1"
          placeholder="输入你的问题…（Enter 发送，Shift+Enter 换行）"
          @input="autoResize"
          @keydown="onKeydown"
        ></textarea>
      </div>
      <button class="send-btn" title="发送" :disabled="uploading" @click="send">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg>
      </button>
    </footer>
    </div>
  </div>

  <!-- 管理员自行注销账号 -->
  <div v-if="cancelModal" class="pwd-overlay" @click.self="cancelModal = false">
    <div class="pwd-modal">
      <h3>注销管理员账号</h3>
      <p>注销后账号将被停用并立即退出登录，无法再次登录；如需恢复或彻底删除账号，请联系初始超级管理员。当前超级管理员不可注销。</p>
      <label class="pwd-field"><span>请输入当前密码确认注销</span><input v-model="cancelPassword" type="password" autocomplete="current-password" maxlength="128" @keyup.enter="doCancelOwnAccount" /></label>
      <div v-if="cancelError" class="pwd-error">{{ cancelError }}</div>
      <div class="pwd-actions">
        <button class="ghost" :disabled="cancelBusy" @click="cancelModal = false">取消</button>
        <button class="pwd-save cancel-save" :disabled="cancelBusy" @click="doCancelOwnAccount">{{ cancelBusy ? '正在注销…' : '确认注销账号' }}</button>
      </div>
    </div>
  </div>

  <!-- 修改自己的登录密码 -->
  <div v-if="pwdModal" class="pwd-overlay" @click.self="pwdModal = false">
    <div class="pwd-modal">
      <h3>修改登录密码</h3>
      <p>修改后请使用新密码登录；当前登录会话仍可使用。</p>
      <label class="pwd-field"><span>当前密码</span><input v-model="pwdForm.old_password" type="password" autocomplete="current-password" maxlength="128" /></label>
      <label class="pwd-field"><span>新密码（至少 6 位）</span><input v-model="pwdForm.new_password" type="password" autocomplete="new-password" maxlength="128" /></label>
      <label class="pwd-field"><span>确认新密码</span><input v-model="pwdForm.confirm" type="password" autocomplete="new-password" maxlength="128" @keyup.enter="saveOwnPassword" /></label>
      <div v-if="pwdError" class="pwd-error">{{ pwdError }}</div>
      <div class="pwd-actions">
        <button class="ghost" :disabled="pwdBusy" @click="pwdModal = false">取消</button>
        <button class="pwd-save" :disabled="pwdBusy" @click="saveOwnPassword">{{ pwdBusy ? '保存中…' : '保存新密码' }}</button>
      </div>
    </div>
  </div>
</template>

<style>
* { box-sizing: border-box; }
html, body, #app { height: 100%; margin: 0; }
body {
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
  color: #1f2329;
  background: #eef1f5;
}

.app {
  display: flex;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  max-width: none;
  margin: 0;
  background: #fff;
  color: #0d0d0d;
  overflow: hidden;
}
.auth-boot { min-height: 100vh; display: flex; align-items: center; justify-content: center; gap: 10px; font-size: 13px; color: #64748b; background: #f4f7fb; }
.auth-boot-spinner { width: 16px; height: 16px; border: 2px solid #cbd5e1; border-top-color: #2563eb; border-radius: 50%; animation: auth-boot-spin 0.8s linear infinite; }
@keyframes auth-boot-spin { to { transform: rotate(360deg); } }

/* ChatGPT 风格左侧导航栏 */
.sidebar {
  width: 256px;
  flex: none;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 12px 10px 10px;
  box-sizing: border-box;
  background: #f9f9f9;
  border-right: 1px solid #ececec;
  z-index: 100;
}
.sidebar-backdrop { display: none; }
.brand { display: flex; align-items: center; gap: 10px; padding: 6px 8px 15px; }
.logo {
  width: 34px; height: 34px; flex: none;
  display: grid; place-items: center;
  background: #0d0d0d;
  color: #fff; font-weight: 800; font-size: 13px;
  border-radius: 10px;
  letter-spacing: 0.02em;
}
.brand-text { display: flex; flex-direction: column; line-height: 1.25; min-width: 0; }
.brand-text b { font-size: 14.5px; font-weight: 700; color: #0d0d0d; }
.brand-text small { font-size: 10px; color: #8f8f8f; letter-spacing: 0.04em; margin-top: 2px; }
.side-section { padding: 0 10px 6px; font-size: 11px; font-weight: 600; color: #8f8f8f; letter-spacing: 0.03em; }
.tabs.side-nav { display: flex; flex-direction: column; gap: 2px; background: transparent; padding: 0; border-radius: 0; }
.tab.side-tab {
  display: flex; align-items: center; gap: 11px;
  width: 100%; height: 40px; padding: 0 11px;
  border: 0; border-radius: 10px;
  background: transparent; color: #0d0d0d;
  font-family: inherit; font-size: 13.5px; font-weight: 500; text-align: left;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}
.tab.side-tab svg { flex: none; color: #5d5d5d; }
.tab.side-tab:hover { background: #ececec; color: #0d0d0d; }
.tab.side-tab.active { background: #ececec; color: #0d0d0d; font-weight: 600; box-shadow: none; }
.tab.side-tab.active svg { color: #0d0d0d; }
.side-spacer { flex: 1; min-height: 12px; }
.side-footer { border-top: 1px solid #ececec; margin-top: 10px; padding-top: 11px; }
.side-footer .side-section { padding-bottom: 5px; }
.user-chip { display: flex; align-items: center; gap: 9px; padding: 7px 8px; border-radius: 10px; background: transparent; border: 0; margin: 0; min-width: 0; }
.user-chip:hover { background: #ececec; }
.user-ava { width: 31px; height: 31px; flex: none; border-radius: 50%; display: grid; place-items: center; background: #10a37f; color: #fff; font-size: 12px; font-weight: 700; }
.user-meta { display: flex; flex-direction: column; line-height: 1.25; min-width: 0; }
.user-meta b { font-size: 12.5px; color: #0d0d0d; max-width: 170px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-meta small { font-size: 10.5px; color: #737373; }
.side-utils { display: flex; gap: 3px; margin-top: 4px; flex-wrap: wrap; }
.ghost {
  border: 0; background: transparent; color: #5d5d5d;
  font-family: inherit; font-size: 12px; cursor: pointer; padding: 6px 8px; border-radius: 8px;
  white-space: nowrap;
}
.ghost:hover { background: #ececec; color: #0d0d0d; }
.ghost:disabled { opacity: 0.5; cursor: not-allowed; }
.side-util { flex: 1; min-width: 58px; padding: 6px 4px; text-align: center; font-size: 11.5px; }
.side-util.cancel-account-btn { color: #b45309; }
.side-util.cancel-account-btn:hover { color: #92400e; background: #fef3c7; }

.main-col { flex: 1; min-width: 0; height: 100%; display: flex; flex-direction: column; overflow: hidden; background: #fff; }

/* 内容区顶栏：仅当前页面标题与在线状态，不再拥挤 */
.topbar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  min-height: 58px;
  padding: 8px 26px;
  box-sizing: border-box;
  background: rgba(255, 255, 255, 0.94);
  border-bottom: 1px solid #ececec;
}
.topbar-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
.sidebar-toggle { display: none; flex: none; width: 36px; height: 36px; border: 0; border-radius: 9px; background: transparent; color: #0d0d0d; cursor: pointer; place-items: center; }
.sidebar-toggle:hover { background: #f1f1f1; }
.page-heading { display: flex; flex-direction: column; line-height: 1.25; min-width: 0; }
.page-kicker { font-size: 10.5px; color: #8f8f8f; letter-spacing: 0.03em; margin-bottom: 2px; white-space: nowrap; }
.page-title { margin: 0; font-size: 16px; font-weight: 650; color: #0d0d0d; letter-spacing: 0.01em; white-space: nowrap; }
.topbar-right { display: flex; align-items: center; gap: 8px; flex: none; }
.status { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px; background: #f7f7f8; font-size: 11.5px; color: #8f8f8f; white-space: nowrap; }
.status .dot { width: 7px; height: 7px; border-radius: 50%; background: #c4c9d1; }
.status.on { color: #047857; background: #ecfdf5; }
.status.on .dot { background: #10a37f; box-shadow: 0 0 0 3px rgba(16, 163, 127, 0.13); }
.status.off { color: #b91c1c; background: #fef2f2; }
.status.off .dot { background: #dc2626; }
.topbar-clear { font-size: 12px; color: #5d5d5d; }

.pwd-overlay { position: fixed; inset: 0; z-index: 160; display: flex; align-items: center; justify-content: center; padding: 20px; background: rgba(15, 23, 42, 0.45); }
.pwd-modal { width: 390px; max-width: 100%; background: #fff; border-radius: 16px; padding: 20px 22px; box-shadow: 0 24px 60px rgba(15, 23, 42, 0.28); }
.pwd-modal h3 { margin: 0 0 7px; font-size: 17px; color: #0f172a; }
.pwd-modal p { margin: 0 0 14px; font-size: 12px; color: #64748b; line-height: 1.65; }
.pwd-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.pwd-field span { font-size: 12px; color: #475569; font-weight: 600; }
.pwd-field input { height: 38px; box-sizing: border-box; border: 1px solid #dbe3ee; border-radius: 9px; padding: 0 10px; font-family: inherit; font-size: 13px; outline: none; }
.pwd-field input:focus { border-color: #60a5fa; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.pwd-error { padding: 7px 9px; border-radius: 8px; background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; font-size: 12px; margin-top: 4px; }
.pwd-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 15px; }
.pwd-save { height: 34px; border: 0; border-radius: 9px; padding: 0 14px; background: #2563eb; color: #fff; font-family: inherit; font-size: 12.5px; font-weight: 600; cursor: pointer; }
.pwd-save:disabled { opacity: 0.55; cursor: wait; }
/* 聊天区 */
.chat {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 26px max(22px, calc((100% - 1180px) / 2));
  display: flex;
  flex-direction: column;
  gap: 18px;
  background: #fff;
}
.sys {
  align-self: center;
  max-width: 80%;
  text-align: center;
  font-size: 12px;
  color: #737373;
  background: #f4f4f4;
  padding: 5px 13px;
  border-radius: 11px;
}
.row { display: flex; gap: 11px; align-items: flex-end; width: 100%; }
.row.me { justify-content: flex-end; }
.row.ai { justify-content: flex-start; }

.avatar {
  flex: none;
  width: 30px; height: 30px;
  display: grid; place-items: center;
  border-radius: 50%;
  font-size: 11.5px; font-weight: 600; color: #fff;
}
.user-av { background: #10a37f; }
.ai-av { background: #0d0d0d; }

.bubble {
  max-width: 78%;
  padding: 11px 16px;
  border-radius: 20px;
  line-height: 1.72;
  font-size: 14px;
  word-break: break-word;
}
.bubble.user {
  background: #f4f4f4;
  color: #0d0d0d;
  border: 1px solid #ececec;
  border-bottom-right-radius: 6px;
}
.bubble.ai {
  background: #fff;
  color: #0d0d0d;
  border: 1px solid #ececec;
  border-bottom-left-radius: 6px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.025);
}
.bubble .text { white-space: pre-wrap; }

.sources {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e6e6e6;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.src-label { font-size: 11px; color: #9a9a9a; }
.src-chip {
  font-size: 11px;
  color: #1d4ed8;
  background: #eff6ff;
  padding: 2px 8px;
  border-radius: 8px;
}

/* 打字指示器 */
.typing { display: flex; gap: 4px; padding: 14px 16px; }
.typing .dot {
  width: 7px; height: 7px; border-radius: 50%;
  background: #b5b5b5;
  animation: blink 1.2s infinite ease-in-out;
}
.typing .dot:nth-child(2) { animation-delay: 0.2s; }
.typing .dot:nth-child(3) { animation-delay: 0.4s; }
@keyframes blink { 0%, 80%, 100% { opacity: 0.25; } 40% { opacity: 1; } }

/* 输入栏 */
.inputbar {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  box-sizing: border-box;
  padding: 10px 22px 18px;
  background: #fff;
  border-top: 0;
}
.icon-btn {
  flex: none;
  width: 42px; height: 44px;
  display: grid; place-items: center;
  border: 1px solid #e5e5e5; background: #fff; color: #5d5d5d;
  border-radius: 22px; cursor: pointer;
}
.icon-btn:hover { background: #f4f4f4; }
.icon-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.input-area {
  flex: 1;
  min-width: 0;
  border: 1px solid #e5e5e5;
  border-radius: 24px;
  padding: 10px 16px;
  background: #fff;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.035);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.input-area:focus-within { border-color: #cfcfcf; box-shadow: 0 3px 16px rgba(0, 0, 0, 0.06); }
.input-area textarea {
  width: 100%;
  border: 0; outline: none; resize: none;
  background: transparent;
  color: #0d0d0d;
  font: inherit; font-size: 14px;
  line-height: 1.6;
  max-height: 120px;
}
.send-btn {
  flex: none;
  width: 42px; height: 42px;
  display: grid; place-items: center;
  border: 0; border-radius: 50%;
  background: #0d0d0d;
  color: #fff; cursor: pointer;
  transition: background 0.15s;
}
.send-btn:hover:not(:disabled) { background: #333; }
.send-btn:disabled { opacity: 0.5; cursor: not-allowed; }

/* 移动端：侧栏收进抽屉，内容区全宽 */
@media (max-width: 900px) {
  .sidebar {
    position: fixed;
    left: 0;
    top: 0;
    bottom: 0;
    height: 100%;
    transform: translateX(-105%);
    transition: transform 0.22s ease;
    box-shadow: none;
  }
  .app.sidebar-open .sidebar {
    transform: translateX(0);
    box-shadow: 14px 0 40px rgba(0, 0, 0, 0.16);
  }
  .sidebar-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 90;
    background: rgba(13, 13, 13, 0.32);
  }
  .sidebar-toggle { display: grid; }
  .main-col { width: 100%; }
  .topbar { padding: 8px 14px; min-height: 54px; }
  .page-kicker { display: none; }
  .page-title { font-size: 15px; }
  .chat { padding: 18px 14px; gap: 14px; }
  .bubble { max-width: 84%; }
  .inputbar { padding: 8px 12px 12px; gap: 7px; }
}
@media (max-width: 520px) {
  .topbar-right .status { font-size: 0; gap: 0; padding: 6px 8px; }
  .topbar-clear { padding: 6px; font-size: 11.5px; }
  .bubble { max-width: 88%; }
}
</style>
