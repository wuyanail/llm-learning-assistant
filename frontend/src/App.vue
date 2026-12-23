<script setup>
import { ref, reactive, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import {
  health, askStream, uploadDocumentAsync, getAuthMe, logoutAccount, changeOwnPassword, cancelOwnAccount,
  listChats, createChat, getChat, appendChatMessage, deleteChat,
} from './api'
import { jobState, activeJobs, startJobPolling, stopJobPolling, refreshJobs, addLocalJob, isJobActive } from './jobs'
import AuthView from './components/AuthView.vue'
import AdminView from './components/AdminView.vue'
import AccountView from './components/AccountView.vue'
import PersonalView from './components/PersonalView.vue'
import MonitoringView from './components/MonitoringView.vue'
import GraphView from './components/GraphView.vue'
import ExamView from './components/ExamView.vue'
import QuestionBankView from './components/QuestionBankView.vue'

const tab = ref('chat') // 'chat' | 'graph' | 'bank' | 'exam' | 'admin'
const sidebarOpen = ref(false)
const userMenuOpen = ref(false)
const currentUser = ref(null)
const authLoading = ref(true)
const isAdmin = computed(() => currentUser.value?.role === 'admin')
const isSuperAdmin = computed(() => isAdmin.value && currentUser.value?.is_super_admin === true)
const userInitial = computed(() => (currentUser.value?.display_name || currentUser.value?.username || 'U').slice(0, 1).toUpperCase())
const pwdModal = ref(false)
const pwdError = ref('')
const pwdBusy = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '', confirm: '' })
const canCancelOwn = computed(() => currentUser.value?.role === 'admin' && !currentUser.value?.is_super_admin)
const pageTitle = computed(() => ({
  chat: '对话', graph: '知识图谱', bank: '题目仓库', exam: '模拟考试', admin: '系统管理',
  profile: '个人信息', account: '账户管理', monitoring: '监控与成本',
}[tab.value] || '对话'))
const cancelModal = ref(false)
const cancelPassword = ref('')
const cancelError = ref('')
const cancelBusy = ref(false)

const messages = ref([]) // { id, role: 'user'|'assistant'|'system'|'typing', content, sources?, time }
const input = ref('')
const jobPanelOpen = ref(false)
const chatUploadMessages = new Map()
const connected = ref(null) // null=检测中, true, false
const chatEl = ref(null)
const fileInput = ref(null)

let msgId = 0
const chats = ref([])
const activeChatId = ref(null)
const chatsLoading = ref(false)
const chatSending = ref(false)

function selectTab(next) {
  tab.value = next
  sidebarOpen.value = false
  userMenuOpen.value = false
}

watch(tab, () => { sidebarOpen.value = false; userMenuOpen.value = false; jobPanelOpen.value = false })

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
  } catch (e) {
    connected.value = false
  }
}

function triggerUpload() {
  fileInput.value && fileInput.value.click()
}

async function submitUploadFile(f) {
  const mid = ++msgId
  messages.value.push({ id: mid, role: 'system', content: `⏳ 正在提交「${f.name}」到后台…`, sources: [], time: now() })
  scrollToBottom()
  try {
    const r = await uploadDocumentAsync(f)
    const job = r.data.job || {}
    if (job.id) {
      addLocalJob(job)
      chatUploadMessages.set(job.id, mid)
    }
    const msg = messages.value.find((m) => m.id === mid)
    if (msg) msg.content = `⏳ 已提交后台解析：「${f.name}」— 可继续提问、切换页面或上传下一批文件`
    refreshJobs()
  } catch (e) {
    const msg = messages.value.find((m) => m.id === mid)
    if (msg) msg.content = `⚠️ 上传失败：「${f.name}」：${e.response?.data?.detail || e.message}`
  } finally {
    scrollToBottom()
  }
}

async function onUpload(ev) {
  const files = [...(ev.target.files || [])]
  ev.target.value = ''
  if (!files.length) return
  // 逐份快速提交到后台队列（只上传文件、不等待解析）；可连续选择下一批
  for (const f of files) await submitUploadFile(f)
}

// 文档后台任务状态回写到聊天中的系统提示
watch(() => jobState.jobs, (jobs) => {
  for (const job of jobs) {
    if (job.kind !== 'documents_upload' || isJobActive(job)) continue
    const mid = chatUploadMessages.get(job.id)
    if (!mid) continue
    chatUploadMessages.delete(job.id)
    const msg = messages.value.find((m) => m.id === mid)
    if (!msg) continue
    if (job.status === 'succeeded') {
      msg.content = `📄 已上传「${job.title}」：后台解析完成，拆分为 ${job.result?.chunks ?? 0} 个片段`
    } else if (job.status === 'failed') {
      msg.content = `⚠️ 上传失败「${job.title}」：${job.error || '请重试'}`
    }
    scrollToBottom()
  }
}, { deep: true })

watch(currentUser, (u) => {
  if (u) startJobPolling()
  else {
    stopJobPolling()
    chatUploadMessages.clear()
  }
}, { immediate: true })

async function send() {
  const q = input.value.trim()
  if (!q || chatSending.value) return
  chatSending.value = true
  try {
    let chatId = activeChatId.value
    if (!chatId) {
      const cr = await createChat(q.replace(/\s+/g, ' ').slice(0, 28))
      chatId = cr.data.chat.id
      activeChatId.value = chatId
      chats.value = [cr.data.chat, ...chats.value.filter((c) => c.id !== chatId)]
    }
    push('user', q)
    input.value = ''
    autoReset()
    await appendChatMessage(chatId, { role: 'user', content: q }).catch(() => {})
    // 取当前聊天此前的多轮上下文（不含刚加入的用户消息、流式占位/系统提示/失败提示）
    const history = messages.value
      .filter((m) => (m.role === 'user' || m.role === 'assistant') && m.content && !m.streaming && !m.content.startsWith('⚠️'))
      .slice(-12)
      .map((m) => ({ role: m.role, content: m.content.slice(0, 8000) }))
    // 注意：上面 push('user', q) 已经执行，所以 history 不包含当前 q（已经在末尾）；后端也有去重保护
    if (history.length && history[history.length - 1].role === 'user' && history[history.length - 1].content.trim() === q) {
      history.pop()
    }
    const idx = messages.value.length
    messages.value.push({ id: ++msgId, role: 'assistant', content: '', sources: [], time: now(), streaming: true })
    const msg = () => messages.value[idx]
    await scrollToBottom()
    try {
      await askStream(q, {
        history,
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
    const assistant = msg()
    if (assistant && assistant.content && chatId) {
      await appendChatMessage(chatId, {
        role: 'assistant', content: assistant.content, sources: assistant.sources || [],
      }).catch(() => {})
    }
    await loadChats()
  } catch (e) {
    push('system', `⚠️ 发送失败：${e.response?.data?.detail || e.message || '请求失败'}`)
  } finally {
    chatSending.value = false
    await scrollToBottom()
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

async function loadChats() {
  if (!currentUser.value) { chats.value = []; return }
  chatsLoading.value = true
  try {
    chats.value = (await listChats()).data.chats || []
  } catch (e) {
    /* 对话列表加载失败不阻塞聊天 */
  } finally {
    chatsLoading.value = false
  }
}

async function startNewChat() {
  if (chatSending.value) return
  activeChatId.value = null
  messages.value = []
  input.value = ''
  tab.value = 'chat'
  sidebarOpen.value = false
  await scrollToBottom()
}

async function openChat(chatId) {
  if (chatSending.value) return
  if (chatId === activeChatId.value) {
    tab.value = 'chat'
    sidebarOpen.value = false
    return
  }
  try {
    const r = await getChat(chatId)
    const chat = r.data.chat
    activeChatId.value = chat.id
    messages.value = chat.messages || []
    tab.value = 'chat'
    sidebarOpen.value = false
    await scrollToBottom()
  } catch (e) {
    push('system', '⚠️ 加载对话失败：' + (e.response?.data?.detail || e.message))
  }
}

async function deleteChatItem(chat) {
  if (chatSending.value) return
  if (!window.confirm(`删除对话「${chat.title}」？删除后不可恢复。`)) return
  try {
    await deleteChat(chat.id)
    if (activeChatId.value === chat.id) {
      activeChatId.value = null
      messages.value = []
    }
    await loadChats()
  } catch (e) {
    push('system', '⚠️ 删除对话失败：' + (e.response?.data?.detail || e.message))
  }
}

// 从知识图谱详情面板发起提问：切回对话页并发送
function askAbout(question) {
  if (chatSending.value) return
  tab.value = 'chat'
  activeChatId.value = null
  messages.value = []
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
    else await loadChats()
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
  activeChatId.value = null
  chats.value = []
  userMenuOpen.value = false
  loadChats()
}

async function doLogout() {
  try { await logoutAccount() } catch (e) { /* ignore */ }
  localStorage.removeItem('llm_auth_token')
  currentUser.value = null
  tab.value = 'chat'
  messages.value = []
  chats.value = []
  activeChatId.value = null
  userMenuOpen.value = false
  pwdModal.value = false
}

function handleAuthExpired() {
  if (!currentUser.value) return
  localStorage.removeItem('llm_auth_token')
  currentUser.value = null
  tab.value = 'chat'
  messages.value = []
  chats.value = []
  activeChatId.value = null
  userMenuOpen.value = false
  pwdModal.value = false
  cancelModal.value = false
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
    chats.value = []
    activeChatId.value = null
    userMenuOpen.value = false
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
onBeforeUnmount(() => {
  window.removeEventListener('llm-auth-expired', handleAuthExpired)
  stopJobPolling()
})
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
    <div v-if="userMenuOpen" class="user-menu-backdrop" @click="userMenuOpen = false"></div>
    <aside class="sidebar">
      <div class="brand">
        <span class="logo">AI</span>
        <div class="brand-text">
          <b>LLM 学习助手</b>
          <small>Learning Workspace</small>
        </div>
      </div>

      <button class="new-chat-btn" :disabled="chatSending" @click="startNewChat">
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
        <span>新对话</span>
      </button>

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
        <button v-if="isSuperAdmin" class="tab side-tab" :class="{ active: tab === 'monitoring' }" @click="selectTab('monitoring')">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l2.5-7 5 14 2.5-7H21"/></svg>
          <span>监控与成本</span>
        </button>
      </nav>

      <div v-if="tab === 'chat'" class="chat-history">
        <div class="chat-history-head">
          <span class="side-section">最近对话</span>
          <span v-if="chats.length" class="chat-count">{{ chats.length }}</span>
        </div>
        <div v-if="chatsLoading && !chats.length" class="chat-history-empty">加载中…</div>
        <div v-else-if="!chats.length" class="chat-history-empty">暂无历史对话<br />发送第一条消息后自动保存</div>
        <ul v-else class="chat-list">
          <li v-for="c in chats" :key="c.id" class="chat-item" :class="{ active: c.id === activeChatId }">
            <button class="chat-open" :disabled="chatSending" :title="c.title" @click="openChat(c.id)">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
              <span class="chat-title">{{ c.title }}</span>
            </button>
            <button class="chat-del" :disabled="chatSending" title="删除对话" @click.stop="deleteChatItem(c)">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13"/></svg>
            </button>
          </li>
        </ul>
      </div>
      <div v-else class="side-spacer"></div>

      <div class="side-footer">
        <div class="user-area">
          <div v-if="userMenuOpen" class="user-menu" role="menu">
            <button class="user-menu-item" role="menuitem" @click="selectTab('profile')">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21c.7-4 3.7-6 8-6s7.3 2 8 6"/></svg>
              <span>个人信息</span>
            </button>
            <button class="user-menu-item" role="menuitem" @click="selectTab('account')">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>
              <span>账户管理</span>
            </button>
            <div class="user-menu-divider"></div>
            <button class="user-menu-item danger" role="menuitem" @click="doLogout">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>
              <span>退出登录</span>
            </button>
          </div>
          <button class="user-chip" :class="{ open: userMenuOpen }" :aria-expanded="userMenuOpen" :title="`${currentUser.username} · ${currentUser.role_label}`" @click="userMenuOpen = !userMenuOpen">
            <span class="user-ava">{{ userInitial }}</span>
            <span class="user-meta">
              <b>{{ currentUser.display_name }}</b>
              <small>{{ currentUser.role_label }}</small>
            </span>
            <svg class="user-chevron" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>
          </button>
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
          <div class="job-center">
            <button class="job-center-btn" :class="{ active: activeJobs.length }" :aria-expanded="jobPanelOpen" title="后台任务（解析/抽取在后台进行，可继续操作）" @click="jobPanelOpen = !jobPanelOpen">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg>
              <span>后台任务</span>
              <em v-if="activeJobs.length">{{ activeJobs.length }}</em>
            </button>
            <div v-if="jobPanelOpen" class="job-panel">
              <div class="job-panel-head"><strong>后台任务</strong><span>处理中也可自由操作或上传下一批</span></div>
              <div v-if="!jobState.jobs.length" class="job-empty">{{ jobState.loading ? '正在加载…' : '暂无后台任务' }}</div>
              <div v-else class="job-list">
                <div v-for="job in jobState.jobs.slice(0, 15)" :key="job.id" class="job-row" :class="job.status">
                  <div class="job-row-top"><span class="job-kind">{{ job.kind_label }}</span><span class="job-status">{{ job.status_label }}</span></div>
                  <div class="job-title" :title="job.title">{{ job.title }}</div>
                  <div class="job-msg">{{ job.status === 'failed' ? job.error : job.message }}</div>
                  <div v-if="isJobActive(job)" class="job-progress"><i :style="{ width: Math.max(3, job.progress || 0) + '%' }"></i></div>
                </div>
              </div>
              <div v-if="jobState.error" class="job-error">{{ jobState.error }}</div>
              <div class="job-panel-foot">自动刷新 · 刷新页面后仍可查询最近任务</div>
            </div>
          </div>
          <span class="status" :class="{ on: connected === true, off: connected === false }">
            <i class="dot"></i>{{ connected === true ? '在线' : connected === false ? '离线' : '连接中' }}
          </span>
          <button v-if="tab === 'chat'" class="ghost topbar-clear" :disabled="chatSending" @click="startNewChat">新对话</button>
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
    <MonitoringView v-if="tab === 'monitoring' && isSuperAdmin" />
    <PersonalView v-if="tab === 'profile'" />
    <AccountView v-if="tab === 'account'" :user="currentUser" @open-password="openPwdModal" @cancel-account="openCancelModal" />

    <footer v-show="tab === 'chat'" class="inputbar">
      <button class="icon-btn" title="上传课程资料（PDF / Word / PPT / TXT / MD，后台解析，可连续上传）" @click="triggerUpload">
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>
      </button>
      <input ref="fileInput" type="file" multiple accept=".pdf,.docx,.pptx,.txt,.md,.markdown" hidden @change="onUpload" />
      <div class="input-area">
        <textarea
          v-model="input"
          rows="1"
          placeholder="输入你的问题…（Enter 发送，Shift+Enter 换行）"
          @input="autoResize"
          @keydown="onKeydown"
        ></textarea>
      </div>
      <button class="send-btn" title="发送" @click="send">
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
.new-chat-btn {
  display: flex; align-items: center; gap: 8px; width: 100%; height: 40px; padding: 0 11px;
  margin-bottom: 14px; border: 1px solid #e5e5e5; border-radius: 11px; background: #fff;
  color: #0d0d0d; font-family: inherit; font-size: 13px; font-weight: 600; cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}
.new-chat-btn:hover:not(:disabled) { background: #ececec; border-color: #dedede; }
.new-chat-btn:disabled { opacity: 0.5; cursor: wait; }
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
.chat-history { flex: 1; min-height: 0; display: flex; flex-direction: column; margin-top: 15px; overflow: hidden; }
.chat-history-head { display: flex; align-items: flex-start; justify-content: space-between; padding-right: 8px; }
.chat-count { margin-top: 1px; font-size: 10px; color: #8f8f8f; background: #ececec; padding: 1px 6px; border-radius: 999px; }
.chat-history-empty { font-size: 11.5px; line-height: 1.75; color: #9a9a9a; padding: 10px 10px; }
.chat-list { flex: 1; min-height: 0; overflow-y: auto; list-style: none; margin: 0; padding: 0 2px 2px; display: flex; flex-direction: column; gap: 2px; }
.chat-item { display: flex; align-items: center; border-radius: 9px; }
.chat-item:hover, .chat-item.active { background: #ececec; }
.chat-open { flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px; height: 35px; padding: 0 9px; border: 0; background: transparent; color: #0d0d0d; font-family: inherit; font-size: 12.5px; text-align: left; cursor: pointer; }
.chat-open svg { flex: none; color: #6b6b6b; }
.chat-open:disabled { opacity: 0.55; cursor: not-allowed; }
.chat-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-del { flex: none; width: 26px; height: 26px; margin-right: 3px; display: grid; place-items: center; border: 0; border-radius: 7px; background: transparent; color: #8f8f8f; cursor: pointer; opacity: 0; transition: opacity 0.12s, background 0.12s; }
.chat-item:hover .chat-del, .chat-item.active .chat-del { opacity: 1; }
.chat-del:hover { background: #dedede; color: #b91c1c; }
.chat-del:disabled { cursor: not-allowed; }
.side-spacer { flex: 1; min-height: 12px; }
.side-footer { position: relative; border-top: 1px solid #ececec; margin-top: 10px; padding-top: 9px; }
.user-area { position: relative; }
.user-menu-backdrop { position: fixed; inset: 0; z-index: 95; background: transparent; }
.user-menu { position: absolute; z-index: 120; left: 0; right: 0; bottom: calc(100% + 8px); padding: 6px; background: #fff; border: 1px solid #e6e6e6; border-radius: 14px; box-shadow: 0 14px 38px rgba(0, 0, 0, 0.14); }
.user-menu-item { display: flex; align-items: center; gap: 10px; width: 100%; padding: 9px 10px; border: 0; border-radius: 9px; background: transparent; color: #0d0d0d; font-family: inherit; font-size: 13px; text-align: left; cursor: pointer; }
.user-menu-item svg { flex: none; color: #5d5d5d; }
.user-menu-item:hover { background: #f4f4f4; }
.user-menu-item.danger { color: #b91c1c; }
.user-menu-item.danger svg { color: #b91c1c; }
.user-menu-item.danger:hover { background: #fef2f2; }
.user-menu-divider { height: 1px; margin: 4px 8px; background: #efefef; }
.user-chip { display: flex; align-items: center; gap: 9px; width: 100%; padding: 7px 8px; border-radius: 10px; background: transparent; border: 0; margin: 0; min-width: 0; font-family: inherit; text-align: left; cursor: pointer; }
.user-chip:hover, .user-chip.open { background: #ececec; }
.user-chevron { flex: none; margin-left: auto; color: #8f8f8f; transition: transform 0.15s; }
.user-chip.open .user-chevron { transform: rotate(180deg); }
.user-ava { width: 31px; height: 31px; flex: none; border-radius: 50%; display: grid; place-items: center; background: #10a37f; color: #fff; font-size: 12px; font-weight: 700; }
.user-meta { display: flex; flex-direction: column; line-height: 1.25; min-width: 0; }
.user-meta b { font-size: 12.5px; color: #0d0d0d; max-width: 155px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-meta small { font-size: 10.5px; color: #737373; }
.ghost {
  border: 0; background: transparent; color: #5d5d5d;
  font-family: inherit; font-size: 12px; cursor: pointer; padding: 6px 8px; border-radius: 8px;
  white-space: nowrap;
}
.ghost:hover { background: #ececec; color: #0d0d0d; }
.ghost:disabled { opacity: 0.5; cursor: not-allowed; }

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
.topbar { position: relative; z-index: 40; }
.job-center { position: relative; }
.job-center-btn { display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 10px; border: 1px solid #e5e5e5; border-radius: 9px; background: #fff; color: #5d5d5d; font-family: inherit; font-size: 11.5px; cursor: pointer; white-space: nowrap; }
.job-center-btn:hover { background: #f7f7f8; color: #0d0d0d; }
.job-center-btn.active { border-color: #a7f3d0; background: #ecfdf5; color: #047857; }
.job-center-btn em { display: inline-grid; place-items: center; min-width: 18px; height: 18px; padding: 0 4px; box-sizing: border-box; border-radius: 999px; background: #0f766e; color: #fff; font-size: 10px; font-style: normal; font-weight: 700; }
.job-panel { position: absolute; right: 0; top: calc(100% + 10px); width: 370px; max-width: calc(100vw - 24px); max-height: 470px; overflow-y: auto; padding: 12px; background: #fff; border: 1px solid #e5e5e5; border-radius: 14px; box-shadow: 0 18px 46px rgba(0, 0, 0, 0.16); z-index: 150; }
.job-panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; padding: 2px 3px 9px; }
.job-panel-head strong { font-size: 13px; color: #0d0d0d; }
.job-panel-head span { font-size: 10px; color: #8f8f8f; }
.job-empty { padding: 18px 6px; font-size: 12px; color: #8f8f8f; text-align: center; }
.job-list { display: flex; flex-direction: column; gap: 7px; }
.job-row { padding: 9px 10px; border: 1px solid #efefef; border-radius: 10px; background: #fafafa; }
.job-row.succeeded { background: #f0fdf4; border-color: #dcfce7; }
.job-row.failed { background: #fef2f2; border-color: #fee2e2; }
.job-row-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.job-kind { font-size: 10px; color: #8f8f8f; }
.job-status { font-size: 10px; font-weight: 600; color: #737373; }
.job-row.running .job-status, .job-row.queued .job-status { color: #b45309; }
.job-row.succeeded .job-status { color: #047857; }
.job-row.failed .job-status { color: #b91c1c; }
.job-title { margin-top: 3px; font-size: 12px; font-weight: 600; color: #0d0d0d; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.job-msg { margin-top: 3px; font-size: 10.5px; line-height: 1.5; color: #737373; word-break: break-word; }
.job-row.failed .job-msg { color: #b91c1c; }
.job-progress { height: 4px; margin-top: 7px; overflow: hidden; border-radius: 999px; background: #e8e8e8; }
.job-progress i { display: block; height: 100%; border-radius: 999px; background: #14b8a6; transition: width 0.2s; }
.job-panel-foot { padding: 9px 3px 1px; font-size: 10px; color: #a3a3a3; text-align: center; }
.job-error { margin-top: 8px; font-size: 10.5px; color: #b91c1c; }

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
  .job-center-btn { padding: 0 7px; }
  .job-center-btn span { display: none; }
  .bubble { max-width: 88%; }
}
</style>
