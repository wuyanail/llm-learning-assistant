<script setup>
import { ref, reactive, nextTick, onMounted } from 'vue'
import { loginAccount } from '../api'

const emit = defineEmits(['authenticated'])

const busy = ref(false)
const error = ref('')
const usernameEl = ref(null)
const passwordEl = ref(null)
const form = reactive({ username: '', password: '' })

async function submit() {
  if (busy.value) return
  error.value = ''
  const username = form.username.trim()
  const password = form.password
  if (!username) { error.value = '请输入用户名'; usernameEl.value?.focus(); return }
  if (!password) { error.value = '请输入密码'; passwordEl.value?.focus(); return }
  busy.value = true
  try {
    const r = await loginAccount(username, password)
    localStorage.setItem('llm_auth_token', r.data.token)
    emit('authenticated', r.data.user)
  } catch (e) {
    error.value = e.response?.data?.detail || e.message || '登录失败，请稍后重试'
    form.password = ''
    nextTick(() => passwordEl.value?.focus())
  } finally {
    busy.value = false
  }
}

onMounted(() => nextTick(() => usernameEl.value?.focus()))
</script>

<template>
  <div class="auth-screen">
    <div class="bg-glow glow-a"></div>
    <div class="bg-glow glow-b"></div>
    <div class="bg-dots"></div>
    <div class="auth-shell">
      <section class="auth-showcase">
        <div class="showcase-top">
          <span class="brand-logo">AI</span>
          <div class="brand-text">
            <b>LLM 学习助手</b>
            <small>智能学习 · 知识管理</small>
          </div>
        </div>
        <div class="hero-copy">
          <span class="eyebrow">LEARN SMARTER</span>
          <h1>把资料变成<br /><em>可理解的知识</em></h1>
          <p>知识图谱 · 公共题库 · 模拟考试 · AI 问答，一站式个人学习空间。</p>
        </div>
        <div class="feature-list">
          <div class="feature-item">
            <span class="feature-ico">◇</span>
            <div><b>知识图谱</b><small>系统图谱全体共享，私有图谱独立构建，共享需管理员审核</small></div>
          </div>
          <div class="feature-item">
            <span class="feature-ico">▤</span>
            <div><b>公共题库</b><small>管理员统一维护，答案与解析按需展开查看</small></div>
          </div>
          <div class="feature-item">
            <span class="feature-ico">✓</span>
            <div><b>模拟考试</b><small>按范围与难度限时组卷，自动判分与逐题解析</small></div>
          </div>
        </div>
        <div class="showcase-foot">安全登录 · 数据按角色隔离 · 让学习更专注</div>
      </section>

      <section class="auth-panel">
        <div class="auth-head">
          <span class="auth-kicker">欢迎回来</span>
          <h2>登录学习空间</h2>
          <p>请输入你的账号和密码继续</p>
        </div>

        <form class="auth-form" @submit.prevent="submit">
          <label class="auth-field">
            <span>用户名</span>
            <div class="input-wrap">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.5"/><path d="M5 20c.8-3.5 3.4-5.5 7-5.5s6.2 2 7 5.5"/></svg>
              <input ref="usernameEl" v-model="form.username" type="text" autocomplete="username" maxlength="24" placeholder="请输入用户名" />
            </div>
          </label>
          <label class="auth-field">
            <span>密码</span>
            <div class="input-wrap">
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/></svg>
              <input ref="passwordEl" v-model="form.password" type="password" autocomplete="current-password" maxlength="128" placeholder="请输入密码" />
            </div>
          </label>
          <div v-if="error" class="auth-error">
            <span>!</span>
            <span>{{ error }}</span>
          </div>
          <button class="auth-submit" type="submit" :disabled="busy">
            <span v-if="busy" class="auth-spinner"></span>
            <span>{{ busy ? '正在登录…' : '登录' }}</span>
            <svg v-if="!busy" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h13"/><path d="m13 6 6 6-6 6"/></svg>
          </button>
        </form>

        <div class="auth-tip">
          <div class="tip-head"><span class="tip-dot"></span>账号说明</div>
          <p>账号由管理员统一创建。初始管理员是唯一的超级管理员，可在「管理 → 用户管理」中创建新的管理员账号或普通用户账号。</p>
          <p>管理员账号不可转为普通用户；普通管理员可自行注销账号，或由超级管理员删除。</p>
          <p class="tip-admin">首次启动默认管理员：<b>admin</b> / <b>admin123456</b>，登录后请及时修改密码。</p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.auth-screen {
  position: relative; min-height: 100vh; box-sizing: border-box; display: flex; align-items: center; justify-content: center;
  padding: 28px 20px; overflow: hidden;
  background: radial-gradient(900px 560px at 8% 2%, #dbeafe 0%, transparent 62%), radial-gradient(800px 560px at 100% 100%, #ccfbf1 0%, transparent 58%), #f2f6fb;
}
.bg-glow { position: absolute; border-radius: 50%; filter: blur(70px); opacity: 0.5; pointer-events: none; }
.glow-a { width: 420px; height: 420px; left: -140px; bottom: -150px; background: #60a5fa; }
.glow-b { width: 380px; height: 380px; right: -120px; top: -120px; background: #2dd4bf; }
.bg-dots {
  position: absolute; inset: 0; pointer-events: none; opacity: 0.38;
  background-image: radial-gradient(rgba(59, 130, 246, 0.35) 1px, transparent 1px);
  background-size: 26px 26px;
  -webkit-mask-image: linear-gradient(125deg, #000 0%, transparent 48%, transparent 100%);
  mask-image: linear-gradient(125deg, #000 0%, transparent 48%, transparent 100%);
}
.auth-shell {
  position: relative; z-index: 1; width: 980px; max-width: 100%; display: grid; grid-template-columns: 1.04fr 0.96fr;
  background: #fff; border: 1px solid rgba(255, 255, 255, 0.85); border-radius: 28px; overflow: hidden;
  box-shadow: 0 34px 90px rgba(30, 64, 175, 0.2), 0 2px 0 rgba(255, 255, 255, 0.8) inset;
}
.auth-showcase {
  position: relative; display: flex; flex-direction: column; padding: 34px 36px 28px; box-sizing: border-box;
  background: linear-gradient(150deg, #0b1736 0%, #16357a 45%, #0f5f6a 105%); color: #fff; overflow: hidden;
}
.auth-showcase::before {
  content: ''; position: absolute; width: 420px; height: 420px; border-radius: 50%; right: -170px; top: -170px;
  background: radial-gradient(circle, rgba(94, 234, 212, 0.42), transparent 68%);
}
.auth-showcase::after {
  content: ''; position: absolute; left: -80px; bottom: -110px; width: 290px; height: 290px; border-radius: 42%;
  background: linear-gradient(135deg, rgba(96, 165, 250, 0.28), rgba(45, 212, 191, 0.1)); transform: rotate(22deg);
  border: 1px solid rgba(255, 255, 255, 0.12);
}
.showcase-top { position: relative; z-index: 1; display: flex; align-items: center; gap: 11px; }
.brand-logo {
  width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center;
  background: linear-gradient(135deg, #60a5fa, #5eead4); color: #0b1736; font-weight: 900; font-size: 15px; letter-spacing: 0.04em;
  box-shadow: 0 8px 20px rgba(45, 212, 191, 0.25);
}
.brand-text { display: flex; flex-direction: column; line-height: 1.25; }
.brand-text b { font-size: 15px; letter-spacing: 0.02em; }
.brand-text small { font-size: 10.5px; color: rgba(226, 232, 240, 0.7); margin-top: 2px; }
.hero-copy { position: relative; z-index: 1; margin-top: 58px; }
.eyebrow { display: inline-flex; align-items: center; gap: 7px; font-size: 10.5px; letter-spacing: 0.2em; font-weight: 700; color: #7dd3fc; }
.eyebrow::before { content: ''; width: 22px; height: 1px; background: #5eead4; }
.hero-copy h1 { margin: 16px 0 14px; font-size: 34px; line-height: 1.32; letter-spacing: 0.01em; font-weight: 800; color: #fff; }
.hero-copy h1 em { font-style: normal; color: #7ff1dd; text-shadow: 0 0 26px rgba(94, 234, 212, 0.28); }
.hero-copy p { margin: 0; font-size: 13px; line-height: 1.8; color: rgba(226, 232, 240, 0.78); max-width: 340px; }
.feature-list { position: relative; z-index: 1; margin-top: 32px; display: flex; flex-direction: column; gap: 9px; }
.feature-item { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border-radius: 12px; background: rgba(255, 255, 255, 0.065); border: 1px solid rgba(255, 255, 255, 0.1); }
.feature-item:hover { background: rgba(255, 255, 255, 0.09); }
.feature-ico { flex: none; width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; background: rgba(94, 234, 212, 0.16); color: #99f6e4; font-size: 13px; font-weight: 700; }
.feature-item b { display: block; font-size: 12.5px; margin-bottom: 2px; color: #f0fdfa; }
.feature-item small { display: block; font-size: 10.5px; line-height: 1.55; color: rgba(203, 213, 225, 0.72); }
.showcase-foot { position: relative; z-index: 1; margin-top: auto; padding-top: 24px; font-size: 10.5px; color: rgba(203, 213, 225, 0.6); letter-spacing: 0.06em; }

.auth-panel { display: flex; flex-direction: column; justify-content: center; padding: 44px 46px 36px; box-sizing: border-box; background: #fff; }
.auth-head { margin-bottom: 24px; }
.auth-kicker { display: inline-flex; padding: 4px 10px; border-radius: 999px; background: #eff6ff; color: #2563eb; font-size: 11px; font-weight: 700; letter-spacing: 0.04em; margin-bottom: 12px; }
.auth-head h2 { margin: 0 0 7px; font-size: 25px; color: #0f172a; letter-spacing: 0.01em; }
.auth-head p { margin: 0; color: #64748b; font-size: 12.5px; }
.auth-form { display: flex; flex-direction: column; gap: 15px; }
.auth-field { display: flex; flex-direction: column; gap: 6px; }
.auth-field > span { font-size: 12px; font-weight: 600; color: #475569; }
.input-wrap { display: flex; align-items: center; gap: 8px; height: 46px; box-sizing: border-box; padding: 0 12px; border: 1.5px solid #dce4ef; border-radius: 12px; background: #f8fafc; color: #94a3b8; transition: border-color 0.15s, box-shadow 0.15s, background 0.15s; }
.input-wrap:focus-within { border-color: #60a5fa; background: #fff; color: #2563eb; box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.1); }
.input-wrap input { flex: 1; min-width: 0; border: 0; outline: none; background: transparent; color: #0f172a; font-size: 14px; font-family: inherit; }
.input-wrap input::placeholder { color: #a7b2c1; }
.auth-error { display: flex; align-items: flex-start; gap: 7px; padding: 9px 11px; border-radius: 10px; background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; font-size: 12.5px; line-height: 1.6; }
.auth-error > span:first-child { flex: none; width: 17px; height: 17px; border-radius: 50%; display: grid; place-items: center; background: #fecaca; color: #991b1b; font-weight: 800; font-size: 11px; margin-top: 1px; }
.auth-submit {
  height: 47px; margin-top: 4px; border: 0; border-radius: 12px; cursor: pointer; font-family: inherit;
  background: linear-gradient(135deg, #2563eb 0%, #4f46e5 55%, #0d9488 125%); color: #fff; font-size: 14px; font-weight: 700;
  box-shadow: 0 14px 26px rgba(59, 130, 246, 0.27); display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  transition: transform 0.15s, filter 0.15s, box-shadow 0.15s;
}
.auth-submit:hover:not(:disabled) { filter: brightness(1.05); transform: translateY(-1px); box-shadow: 0 17px 30px rgba(59, 130, 246, 0.32); }
.auth-submit:active:not(:disabled) { transform: translateY(0); }
.auth-submit:disabled { opacity: 0.68; cursor: wait; }
.auth-spinner { width: 13px; height: 13px; border: 2px solid rgba(255, 255, 255, 0.38); border-top-color: #fff; border-radius: 50%; animation: auth-spin 0.8s linear infinite; }
@keyframes auth-spin { to { transform: rotate(360deg); } }
.auth-tip { margin-top: 22px; padding: 14px 15px; border-radius: 12px; background: #f8fafc; border: 1px solid #e8edf5; }
.tip-head { display: flex; align-items: center; gap: 6px; font-size: 11.5px; font-weight: 700; color: #475569; margin-bottom: 6px; }
.tip-dot { width: 6px; height: 6px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.14); }
.auth-tip p { margin: 0; font-size: 11.5px; line-height: 1.75; color: #64748b; }
.auth-tip p + p { margin-top: 4px; }
.auth-tip p.tip-admin b { color: #1e293b; }
@media (max-width: 820px) {
  .auth-shell { grid-template-columns: 1fr; width: 520px; }
  .auth-showcase { padding: 24px 24px 22px; }
  .hero-copy { margin-top: 26px; }
  .hero-copy h1 { font-size: 27px; margin: 12px 0 10px; }
  .feature-list, .showcase-foot { display: none; }
  .auth-panel { padding: 28px 26px 26px; }
}
</style>
