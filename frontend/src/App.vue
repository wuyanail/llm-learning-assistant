<script setup>
import { ref, reactive, computed, nextTick, onMounted, onBeforeUnmount } from 'vue'
import {
  health, askStream, upload, getAuthMe, logoutAccount, changeOwnPassword, cancelOwnAccount,
} from './api'
import AuthView from './components/AuthView.vue'
import AdminView from './components/AdminView.vue'
import GraphView from './components/GraphView.vue'
import ExamView from './components/ExamView.vue'
import QuestionBankView from './components/QuestionBankView.vue'

const tab = ref('chat') // 'chat' | 'graph' | 'bank' | 'exam' | 'admin'
const currentUser = ref(null)
const authLoading = ref(true)
const isAdmin = computed(() => currentUser.value?.role === 'admin')
const userInitial = computed(() => (currentUser.value?.display_name || currentUser.value?.username || 'U').slice(0, 1).toUpperCase())
const pwdModal = ref(false)
const pwdError = ref('')
const pwdBusy = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
const canCancelOwn = computed(() => currentUser.value?.role === 'admin' && !currentUser.value?.is_super_admin)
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
  <div v-else class="app" :class="{ wide: tab !== 'chat' }">
    <header class="topbar">
      <div class="brand">
        <span class="logo">AI</span>
        <span class="title">LLM 学习助手</span>
        <span class="status" :class="{ on: connected === true, off: connected === false }">
          <i class="dot"></i>{{ connected === true ? '在线' : connected === false ? '离线' : '连接中' }}
        </span>
      </div>
      <nav class="tabs">
        <button class="tab" :class="{ active: tab === 'chat' }" @click="tab = 'chat'">对话</button>
        <button class="tab" :class="{ active: tab === 'graph' }" @click="tab = 'graph'">知识图谱</button>
        <button class="tab" :class="{ active: tab === 'bank' }" @click="tab = 'bank'">题库</button>
        <button class="tab" :class="{ active: tab === 'exam' }" @click="tab = 'exam'">考试</button>
        <button v-if="isAdmin" class="tab" :class="{ active: tab === 'admin' }" @click="tab = 'admin'">管理</button>
      </nav>
      <div class="topbar-right">
        <button v-if="tab === 'chat'" class="ghost" @click="clearChat">清空</button>
        <div class="user-chip" :title="`${currentUser.username} · ${currentUser.role_label}`">
          <span class="user-ava">{{ userInitial }}</span>
          <span class="user-meta">
            <b>{{ currentUser.display_name }}</b>
            <small>{{ currentUser.role_label }}</small>
          </span>
        </div>
        <button class="ghost" @click="openPwdModal">修改密码</button>
        <button v-if="canCancelOwn" class="ghost cancel-account-btn" title="注销当前管理员账号（停用并退出登录）" @click="openCancelModal">注销账号</button>
        <button class="ghost" @click="doLogout">退出</button>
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
  flex-direction: column;
  height: 100%;
  max-width: 860px;
  margin: 0 auto;
  background: #f7f8fa;
  box-shadow: 0 0 30px rgba(0, 0, 0, 0.06);
  transition: max-width 0.2s ease;
}
.app.wide { max-width: 1180px; }
.auth-boot { min-height: 100vh; display: flex; align-items: center; justify-content: center; gap: 10px; font-size: 13px; color: #64748b; background: #f4f7fb; }
.auth-boot-spinner { width: 16px; height: 16px; border: 2px solid #cbd5e1; border-top-color: #2563eb; border-radius: 50%; animation: auth-boot-spin 0.8s linear infinite; }
@keyframes auth-boot-spin { to { transform: rotate(360deg); } }

/* 顶栏 */
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 18px;
  background: #fff;
  border-bottom: 1px solid #e6e8eb;
}
.topbar-right { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 4px; }
.user-chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 9px 2px 2px; border-radius: 999px; background: #f4f7fb; border: 1px solid #e4ebf4; margin: 0 2px; }
.user-ava { width: 27px; height: 27px; border-radius: 50%; display: grid; place-items: center; background: linear-gradient(135deg, #3b82f6, #6366f1); color: #fff; font-size: 12px; font-weight: 700; }
.user-meta { display: flex; flex-direction: column; line-height: 1.18; }
.user-meta b { font-size: 11.5px; color: #1e293b; max-width: 96px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-meta small { font-size: 10px; color: #64748b; }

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
.brand { display: flex; align-items: center; gap: 10px; }
.logo {
  width: 32px; height: 32px;
  display: grid; place-items: center;
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #fff; font-weight: 700; font-size: 14px;
  border-radius: 9px;
}
.title { font-weight: 600; font-size: 16px; }
.status {
  display: flex; align-items: center; gap: 5px;
  font-size: 12px; color: #9aa1ab;
}
.status .dot { width: 8px; height: 8px; border-radius: 50%; background: #c4c9d1; }
.status.on { color: #16a34a; }
.status.on .dot { background: #16a34a; box-shadow: 0 0 0 3px rgba(22, 163, 74, 0.15); }
.status.off { color: #dc2626; }
.status.off .dot { background: #dc2626; }
.ghost {
  border: 0; background: transparent; color: #7a828d;
  font-size: 13px; cursor: pointer; padding: 6px 10px; border-radius: 8px;
}
.ghost:hover { background: #f0f2f5; color: #333; }
.ghost-spacer { width: 44px; }
.tabs {
  display: flex;
  gap: 4px;
  background: #f1f3f6;
  padding: 3px;
  border-radius: 10px;
}
.tab {
  border: 0;
  background: transparent;
  padding: 6px 16px;
  border-radius: 8px;
  font-size: 13px;
  color: #5b6472;
  cursor: pointer;
  font-family: inherit;
  transition: background 0.15s, color 0.15s;
}
.tab:hover { color: #333; }
.tab.active {
  background: #fff;
  color: #2563eb;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

/* 聊天区 */
.chat {
  flex: 1;
  overflow-y: auto;
  padding: 20px 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.sys {
  align-self: center;
  max-width: 80%;
  text-align: center;
  font-size: 12px;
  color: #9aa1ab;
  background: #eef0f3;
  padding: 5px 12px;
  border-radius: 12px;
}
.row { display: flex; gap: 10px; align-items: flex-end; }
.row.me { justify-content: flex-end; }
.row.ai { justify-content: flex-start; }

.avatar {
  flex: none;
  width: 34px; height: 34px;
  display: grid; place-items: center;
  border-radius: 10px;
  font-size: 13px; font-weight: 600; color: #fff;
}
.user-av { background: #22c55e; }
.ai-av { background: linear-gradient(135deg, #3b82f6, #2563eb); }

.bubble {
  max-width: 76%;
  padding: 10px 14px;
  border-radius: 16px;
  line-height: 1.65;
  font-size: 14px;
  word-break: break-word;
}
.bubble.user {
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #fff;
  border-bottom-right-radius: 4px;
}
.bubble.ai {
  background: #fff;
  border: 1px solid #eceef1;
  border-bottom-left-radius: 4px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.03);
}
.bubble .text { white-space: pre-wrap; }

.sources {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e6e8eb;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.src-label { font-size: 11px; color: #b0b6be; }
.src-chip {
  font-size: 11px;
  color: #4b6bfb;
  background: #eef2ff;
  padding: 2px 8px;
  border-radius: 8px;
}

/* 打字指示器 */
.typing { display: flex; gap: 4px; padding: 14px 16px; }
.typing .dot {
  width: 7px; height: 7px; border-radius: 50%;
  background: #b6bcc5;
  animation: blink 1.2s infinite ease-in-out;
}
.typing .dot:nth-child(2) { animation-delay: 0.2s; }
.typing .dot:nth-child(3) { animation-delay: 0.4s; }
@keyframes blink { 0%, 80%, 100% { opacity: 0.25; } 40% { opacity: 1; } }

/* 输入栏 */
.inputbar {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  padding: 12px 16px;
  background: #fff;
  border-top: 1px solid #e6e8eb;
}
.icon-btn {
  flex: none;
  width: 40px; height: 40px;
  display: grid; place-items: center;
  border: 1px solid #e2e5ea; background: #fff; color: #5b6472;
  border-radius: 12px; cursor: pointer;
}
.icon-btn:hover { background: #f0f2f5; }
.icon-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.input-area {
  flex: 1;
  border: 1px solid #e2e5ea;
  border-radius: 12px;
  padding: 8px 12px;
  background: #fafbfc;
}
.input-area textarea {
  width: 100%;
  border: 0; outline: none; resize: none;
  background: transparent;
  font: inherit; font-size: 14px;
  line-height: 1.5;
  max-height: 120px;
}
.send-btn {
  flex: none;
  width: 40px; height: 40px;
  display: grid; place-items: center;
  border: 0; border-radius: 12px;
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #fff; cursor: pointer;
}
.send-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
