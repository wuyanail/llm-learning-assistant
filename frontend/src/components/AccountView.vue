<script setup>
import { computed } from 'vue'

const props = defineProps({ user: { type: Object, default: null } })
const emit = defineEmits(['open-password', 'cancel-account'])
const isOrdinaryAdmin = computed(() => props.user?.role === 'admin' && !props.user?.is_super_admin)
</script>

<template>
  <div class="account-view">
    <div class="account-wrap">
      <div class="account-head">
        <span class="account-eyebrow">ACCOUNT</span>
        <h2>账户管理</h2>
        <p>管理你的登录密码与账号状态。</p>
      </div>

      <section class="account-card">
        <div class="account-profile">
          <span class="account-avatar">{{ (user?.display_name || user?.username || 'U').slice(0, 1).toUpperCase() }}</span>
          <div class="account-name">
            <b>{{ user?.display_name || user?.username }}</b>
            <span>{{ user?.username }}</span>
          </div>
          <span class="account-role" :class="{ super: user?.is_super_admin }">{{ user?.role_label }}</span>
        </div>
        <div class="account-meta">
          <div><span>用户 ID</span><b>{{ user?.id }}</b></div>
          <div><span>账号状态</span><b>{{ user?.active ? '正常启用' : '已停用' }}</b></div>
          <div><span>创建时间</span><b>{{ user?.created_at }}</b></div>
        </div>
      </section>

      <section class="account-card">
        <div class="setting-row">
          <div>
            <b>登录密码</b>
            <p>建议定期更换密码；修改后当前登录会话仍可使用。</p>
          </div>
          <button class="account-btn" @click="emit('open-password')">修改密码</button>
        </div>
        <template v-if="isOrdinaryAdmin">
          <div class="setting-divider"></div>
          <div class="setting-row">
            <div>
              <b>注销管理员账号</b>
              <p>注销后账号立即停用并退出登录，无法再次登录；之后可由超级管理员删除。</p>
            </div>
            <button class="account-btn danger" @click="emit('cancel-account')">注销账号</button>
          </div>
        </template>
        <template v-if="user?.is_super_admin">
          <div class="setting-divider"></div>
          <div class="setting-note">初始超级管理员是系统唯一超级管理员，不可降级、停用、注销或删除。</div>
        </template>
      </section>
    </div>
  </div>
</template>

<style scoped>
.account-view { flex: 1; min-height: 0; overflow-y: auto; background: #fff; padding: 32px 30px 50px; box-sizing: border-box; }
.account-wrap { max-width: 760px; margin: 0 auto; }
.account-head { margin-bottom: 22px; }
.account-eyebrow { font-size: 10.5px; letter-spacing: 0.16em; font-weight: 700; color: #8f8f8f; }
.account-head h2 { margin: 8px 0 6px; font-size: 24px; color: #0d0d0d; font-weight: 700; }
.account-head p { margin: 0; font-size: 13px; color: #737373; }
.account-card { background: #fff; border: 1px solid #e8e8e8; border-radius: 18px; padding: 20px 22px; margin-bottom: 16px; }
.account-profile { display: flex; align-items: center; gap: 13px; margin-bottom: 17px; }
.account-avatar { width: 46px; height: 46px; border-radius: 50%; display: grid; place-items: center; background: #10a37f; color: #fff; font-weight: 700; font-size: 18px; flex: none; }
.account-name { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.account-name b { font-size: 16px; color: #0d0d0d; }
.account-name span { font-size: 12px; color: #8f8f8f; }
.account-role { margin-left: auto; padding: 4px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 600; color: #1d4ed8; background: #eff6ff; }
.account-role.super { color: #6d28d9; background: #f5f3ff; }
.account-meta { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; border-top: 1px solid #f0f0f0; padding-top: 14px; }
.account-meta div { display: flex; flex-direction: column; gap: 4px; }
.account-meta span { font-size: 11px; color: #8f8f8f; }
.account-meta b { font-size: 12.5px; font-weight: 500; color: #333; word-break: break-all; }
.setting-row { display: flex; align-items: center; justify-content: space-between; gap: 18px; }
.setting-row b { font-size: 14px; color: #0d0d0d; }
.setting-row p { margin: 5px 0 0; font-size: 12px; line-height: 1.7; color: #737373; max-width: 480px; }
.setting-divider { height: 1px; background: #f0f0f0; margin: 16px 0; }
.setting-note { font-size: 12px; color: #737373; line-height: 1.7; }
.account-btn { flex: none; height: 34px; padding: 0 15px; border-radius: 9px; border: 1px solid #e5e5e5; background: #fff; color: #0d0d0d; font-family: inherit; font-size: 12.5px; font-weight: 600; cursor: pointer; white-space: nowrap; }
.account-btn:hover { background: #f4f4f4; }
.account-btn.danger { color: #b45309; border-color: #fde68a; background: #fffbeb; }
.account-btn.danger:hover { background: #fef3c7; }
@media (max-width: 640px) {
  .account-view { padding: 20px 14px 36px; }
  .account-meta { grid-template-columns: 1fr; }
  .setting-row { align-items: flex-start; flex-direction: column; }
}
</style>
