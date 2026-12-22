<script setup>
import { ref, reactive, nextTick, onMounted } from 'vue'
import { loginAccount, registerAccount } from '../api'

defineProps({ allowRegistration: { type: Boolean, default: true } })
const emit = defineEmits(['authenticated'])

const mode = ref('login')
const busy = ref(false)
const error = ref('')
const usernameEl = ref(null)
const form = reactive({ username: '', password: '', display_name: '', confirm: '' })

function switchMode(next) {
  if (busy.value) return
  mode.value = next
  error.value = ''
  nextTick(() => usernameEl.value?.focus())
}

async function submit() {
  if (busy.value) return
  error.value = ''
  const username = form.username.trim()
  const password = form.password
  if (!username) { error.value = '请输入用户名'; return }
  if (!password) { error.value = '请输入密码'; return }
  if (mode.value === 'register') {
    if (password.length < 6) { error.value = '密码至少需要 6 位'; return }
    if (password !== form.confirm) { error.value = '两次输入的密码不一致'; return }
  }
  busy.value = true
  try {
    const r = mode.value === 'login'
      ? await loginAccount(username, password)
      : await registerAccount({ username, password, display_name: form.display_name.trim() })
    localStorage.setItem('llm_auth_token', r.data.token)
    emit('authenticated', r.data.user)
  } catch (e) {
    error.value = e.response?.data?.detail || e.message || '请求失败'
  } finally {
    busy.value = false
  }
}

onMounted(() => nextTick(() => usernameEl.value?.focus()))
</script>

<template>
  <div class="auth-screen">
    <div class="auth-orb orb-a"></div>
    <div class="auth-orb orb-b"></div>
    <div class="auth-panel">
      <div class="auth-brand">
        <span class="auth-logo">AI</span>
        <div>
          <h1>LLM 学习助手</h1>
          <p>知识图谱 · 题库 · 模拟考试 · AI 问答</p>
        </div>
      </div>
      <div class="auth-tabs">
        <button type="button" :class="{ active: mode === 'login' }" :disabled="busy" @click="switchMode('login')">账号登录</button>
        <button v-if="allowRegistration" type="button" :class="{ active: mode === 'register' }" :disabled="busy" @click="switchMode('register')">注册普通用户</button>
      </div>
      <form class="auth-form" @submit.prevent="submit">
        <label class="auth-field">
          <span>用户名</span>
          <input ref="usernameEl" v-model="form.username" type="text" autocomplete="username" maxlength="24" placeholder="请输入用户名" />
        </label>
        <label v-if="mode === 'register'" class="auth-field">
          <span>显示名称 <small>可选</small></span>
          <input v-model="form.display_name" type="text" maxlength="30" placeholder="例如：小明" />
        </label>
        <label class="auth-field">
          <span>密码</span>
          <input v-model="form.password" type="password" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" maxlength="128" placeholder="请输入密码" />
        </label>
        <label v-if="mode === 'register'" class="auth-field">
          <span>确认密码</span>
          <input v-model="form.confirm" type="password" autocomplete="new-password" maxlength="128" placeholder="请再次输入密码" />
        </label>
        <div v-if="error" class="auth-error">{{ error }}</div>
        <button class="auth-submit" type="submit" :disabled="busy">
          <span v-if="busy" class="auth-spinner"></span>{{ busy ? '请稍候…' : mode === 'login' ? '登录' : '注册并登录' }}
        </button>
      </form>
      <div class="auth-tip">
        <template v-if="mode === 'register'">普通用户可浏览系统知识图谱与题库、构建自己的私有图谱并申请共享、申请提交题目；共享图谱与提交题目需管理员审核。</template>
        <template v-else>首次启动默认管理员账号：<b>admin</b> / <b>admin123456</b>（登录后请点击右上角「修改密码」修改）。普通用户可自行注册。</template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.auth-screen {
  position: relative; min-height: 100vh; box-sizing: border-box; display: flex; align-items: center; justify-content: center;
  padding: 24px; overflow: hidden;
  background: radial-gradient(1100px 650px at 12% 0%, #e0e7ff 0%, transparent 60%), radial-gradient(900px 600px at 100% 100%, #ccfbf1 0%, transparent 55%), #f4f7fb;
}
.auth-orb { position: absolute; border-radius: 50%; filter: blur(8px); opacity: 0.55; pointer-events: none; }
.orb-a { width: 360px; height: 360px; left: -120px; bottom: -110px; background: linear-gradient(135deg, #93c5fd, #818cf8); }
.orb-b { width: 300px; height: 300px; right: -100px; top: -100px; background: linear-gradient(135deg, #5eead4, #38bdf8); }
.auth-panel {
  position: relative; z-index: 1; width: 430px; max-width: 100%; box-sizing: border-box;
  background: rgba(255, 255, 255, 0.92); backdrop-filter: blur(14px);
  border: 1px solid rgba(255, 255, 255, 0.85); border-radius: 24px;
  padding: 30px 32px 26px; box-shadow: 0 28px 70px rgba(30, 64, 175, 0.18);
}
.auth-brand { display: flex; align-items: center; gap: 13px; margin-bottom: 22px; }
.auth-logo {
  width: 50px; height: 50px; border-radius: 15px; display: grid; place-items: center;
  background: linear-gradient(135deg, #3b82f6, #6366f1); color: #fff; font-weight: 800; font-size: 19px;
  box-shadow: 0 8px 20px rgba(59, 130, 246, 0.35);
}
.auth-brand h1 { margin: 0 0 3px; font-size: 22px; color: #0f172a; letter-spacing: 0.01em; }
.auth-brand p { margin: 0; font-size: 12px; color: #64748b; }
.auth-tabs { display: flex; gap: 6px; padding: 4px; border-radius: 12px; background: #f1f5f9; margin-bottom: 18px; }
.auth-tabs button { flex: 1; height: 36px; border: 0; border-radius: 9px; background: transparent; color: #64748b; font-size: 13px; font-weight: 600; cursor: pointer; font-family: inherit; }
.auth-tabs button.active { background: #fff; color: #1d4ed8; box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08); }
.auth-tabs button:disabled { cursor: not-allowed; opacity: 0.6; }
.auth-form { display: flex; flex-direction: column; gap: 13px; }
.auth-field { display: flex; flex-direction: column; gap: 5px; }
.auth-field > span { font-size: 12px; font-weight: 600; color: #475569; }
.auth-field small { font-weight: 400; color: #94a3b8; margin-left: 4px; }
.auth-field input {
  height: 42px; box-sizing: border-box; border: 1.5px solid #dbe3ed; border-radius: 11px; background: #fbfcfe;
  padding: 0 12px; font-size: 14px; color: #0f172a; outline: none; font-family: inherit;
}
.auth-field input:focus { border-color: #60a5fa; background: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12); }
.auth-error { padding: 9px 11px; border-radius: 9px; background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; font-size: 12.5px; line-height: 1.6; }
.auth-submit {
  height: 44px; margin-top: 3px; border: 0; border-radius: 11px; cursor: pointer; font-family: inherit;
  background: linear-gradient(135deg, #3b82f6, #4f46e5); color: #fff; font-size: 14px; font-weight: 700;
  box-shadow: 0 10px 22px rgba(59, 130, 246, 0.28);
  display: inline-flex; align-items: center; justify-content: center; gap: 8px;
}
.auth-submit:hover:not(:disabled) { filter: brightness(1.04); }
.auth-submit:disabled { opacity: 0.65; cursor: wait; }
.auth-spinner { width: 13px; height: 13px; border: 2px solid rgba(255, 255, 255, 0.4); border-top-color: #fff; border-radius: 50%; animation: auth-spin 0.8s linear infinite; }
@keyframes auth-spin { to { transform: rotate(360deg); } }
.auth-tip { margin-top: 17px; padding-top: 13px; border-top: 1px dashed #e2e8f0; font-size: 11.5px; color: #64748b; line-height: 1.8; }
.auth-tip b { color: #1e293b; }
</style>
