<script setup>
import { ref, computed, onMounted } from 'vue'
import { getProfileActivity } from '../api'

const props = defineProps({ user: { type: Object, default: null } })

const loading = ref(true)
const error = ref('')
const data = ref(null)
const mode = ref('questions') // questions | checkin
const hovered = ref(null)

const days = computed(() => data.value?.days || [])
const weeks = computed(() => {
  const out = []
  let prevMonth = ''
  const list = days.value
  for (let i = 0; i < list.length; i += 7) {
    const chunk = list.slice(i, i + 7)
    const month = (chunk[0]?.date || '').slice(5, 7)
    const label = month && month !== prevMonth ? `${Number(month)}月` : ''
    out.push({ days: chunk, label })
    if (month) prevMonth = month
  }
  return out
})
const dowLabels = ['', '一', '', '三', '', '五', '']
const detailDay = computed(() => hovered.value || days.value[days.value.length - 1] || null)
const hasActivity = computed(() => (data.value?.total_questions || 0) > 0 || (data.value?.checkin_days || 0) > 0)

function cellLevel(d) {
  if (mode.value === 'checkin') return d.checked_in ? 4 : 0
  if (!d.checked_in && !d.questions) return 0
  if (d.questions < 3) return 1
  if (d.questions < 6) return 2
  if (d.questions < 10) return 3
  return 4
}
function cellTitle(d) {
  return `${d.date} · 刷题 ${d.questions} 题 · ${d.checked_in ? '已打卡' : '未打卡'}`
}

async function load() {
  loading.value = true
  error.value = ''
  hovered.value = null
  try {
    const r = await getProfileActivity()
    data.value = r.data
  } catch (e) {
    error.value = e.response?.data?.detail || e.message || '加载学习记录失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="personal-view">
    <div class="pf-wrap">
      <div class="pf-head">
        <span class="pf-eyebrow">LEARNING ACTIVITY</span>
        <h2>学习热力图</h2>
        <p>根据已提交的模拟考试统计：实际作答题数计入刷题量，提交试卷的日期计为打卡。</p>
      </div>

      <div v-if="loading" class="pf-state">正在加载学习记录…</div>
      <div v-else-if="error" class="pf-state err">
        <span>{{ error }}</span>
        <button class="pf-retry" @click="load">重试</button>
      </div>
      <template v-else-if="data">
        <div class="pf-stats">
          <div class="pf-stat">
            <span class="pf-stat-label">累计刷题</span>
            <div class="pf-stat-num">{{ data.total_questions }}<small>题</small></div>
            <span class="pf-stat-sub">已提交考试中的作答题数</span>
          </div>
          <div class="pf-stat">
            <span class="pf-stat-label">打卡天数</span>
            <div class="pf-stat-num">{{ data.checkin_days }}<small>天</small></div>
            <span class="pf-stat-sub">有提交记录的日期</span>
          </div>
          <div class="pf-stat">
            <span class="pf-stat-label">当前连续</span>
            <div class="pf-stat-num">{{ data.current_streak }}<small>天</small></div>
            <span class="pf-stat-sub">连续打卡中</span>
          </div>
          <div class="pf-stat">
            <span class="pf-stat-label">最长连续</span>
            <div class="pf-stat-num">{{ data.longest_streak }}<small>天</small></div>
            <span class="pf-stat-sub">历史最长打卡</span>
          </div>
        </div>

        <section class="pf-card">
          <div class="pf-card-head">
            <div>
              <h3>近一年记录</h3>
              <p>{{ data.start_date }} 至 {{ data.end_date }} · 近一年刷题 {{ data.range_questions }} 题 · 打卡 {{ data.range_checkin_days }} 天</p>
            </div>
            <div class="pf-toggle">
              <button :class="{ active: mode === 'questions' }" @click="mode = 'questions'">刷题量</button>
              <button :class="{ active: mode === 'checkin' }" @click="mode = 'checkin'">打卡天数</button>
            </div>
          </div>

          <div class="hm-scroll">
            <div class="hm-inner">
              <div class="hm-months">
                <span v-for="(w, wi) in weeks" :key="wi" class="hm-month">{{ w.label }}</span>
              </div>
              <div class="hm-body">
                <div class="hm-dow">
                  <span v-for="(x, xi) in dowLabels" :key="xi">{{ x }}</span>
                </div>
                <div class="hm-grid">
                  <span
                    v-for="d in days" :key="d.date"
                    class="hm-cell" :class="['l' + cellLevel(d), { today: d.date === data.today, hovered: detailDay && detailDay.date === d.date }]"
                    :title="cellTitle(d)"
                    @mouseenter="hovered = d"
                    @mouseleave="hovered = null"
                  ></span>
                </div>
              </div>
            </div>
          </div>

          <div class="hm-foot">
            <div v-if="detailDay" class="hm-detail">
              <b>{{ detailDay.date }}</b>
              <span>刷题 {{ detailDay.questions }} 题</span>
              <span class="hm-status" :class="{ on: detailDay.checked_in }">{{ detailDay.checked_in ? '已打卡' : '未打卡' }}</span>
            </div>
            <div class="hm-legend">
              <span>{{ mode === 'checkin' ? '未打卡' : '少' }}</span>
              <i class="hm-swatch l0"></i><i class="hm-swatch l1"></i><i class="hm-swatch l2"></i><i class="hm-swatch l3"></i><i class="hm-swatch l4"></i>
              <span>{{ mode === 'checkin' ? '已打卡' : '多' }}</span>
            </div>
          </div>
          <div v-if="!hasActivity" class="hm-empty">还没有刷题记录，完成并提交一次模拟考试后，会自动在这里点亮打卡方格。</div>
        </section>
      </template>
    </div>
  </div>
</template>

<style scoped>
.personal-view { flex: 1; min-height: 0; overflow-y: auto; background: #fff; padding: 30px 30px 48px; box-sizing: border-box; }
.pf-wrap { max-width: 1120px; margin: 0 auto; }
.pf-head { margin-bottom: 20px; }
.pf-eyebrow { font-size: 10.5px; letter-spacing: 0.16em; font-weight: 700; color: #8f8f8f; }
.pf-head h2 { margin: 8px 0 6px; font-size: 24px; color: #0d0d0d; font-weight: 700; }
.pf-head p { margin: 0; font-size: 13px; color: #737373; line-height: 1.65; }
.pf-state { padding: 40px 20px; text-align: center; color: #737373; font-size: 13px; border: 1px dashed #e5e5e5; border-radius: 16px; }
.pf-state.err { display: flex; flex-direction: column; align-items: center; gap: 12px; color: #b91c1c; }
.pf-retry { height: 32px; padding: 0 14px; border: 1px solid #e5e5e5; border-radius: 8px; background: #fff; font-family: inherit; font-size: 12.5px; cursor: pointer; }
.pf-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
.pf-stat { padding: 17px 18px; background: #fff; border: 1px solid #e8e8e8; border-radius: 16px; display: flex; flex-direction: column; gap: 5px; }
.pf-stat-label { font-size: 12px; color: #737373; }
.pf-stat-num { font-size: 27px; font-weight: 750; line-height: 1.2; color: #0d0d0d; letter-spacing: -0.02em; }
.pf-stat-num small { font-size: 12px; font-weight: 500; color: #8f8f8f; margin-left: 4px; }
.pf-stat-sub { font-size: 10.5px; color: #9a9a9a; line-height: 1.5; }
.pf-card { padding: 20px 22px 18px; background: #fff; border: 1px solid #e8e8e8; border-radius: 18px; }
.pf-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; margin-bottom: 16px; }
.pf-card-head h3 { margin: 0 0 5px; font-size: 15px; color: #0d0d0d; font-weight: 650; }
.pf-card-head p { margin: 0; font-size: 11.5px; color: #8f8f8f; line-height: 1.6; }
.pf-toggle { display: inline-flex; padding: 3px; gap: 2px; background: #f2f2f2; border-radius: 9px; flex: none; }
.pf-toggle button { border: 0; background: transparent; padding: 5px 11px; border-radius: 7px; color: #737373; font-family: inherit; font-size: 12px; cursor: pointer; white-space: nowrap; }
.pf-toggle button.active { background: #fff; color: #0d0d0d; font-weight: 600; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08); }
.hm-scroll { overflow-x: auto; padding: 2px 0 8px; }
.hm-inner { width: max-content; }
.hm-months { display: flex; margin-left: 24px; height: 16px; }
.hm-month { width: 14px; margin-right: 3px; flex: none; font-size: 10px; color: #8f8f8f; white-space: nowrap; overflow: visible; }
.hm-body { display: flex; gap: 6px; }
.hm-dow { width: 18px; flex: none; display: grid; grid-template-rows: repeat(7, 14px); gap: 3px; font-size: 9.5px; color: #8f8f8f; line-height: 14px; text-align: right; }
.hm-grid { display: grid; grid-auto-flow: column; grid-template-rows: repeat(7, 14px); grid-auto-columns: 14px; gap: 3px; }
.hm-cell { width: 14px; height: 14px; border-radius: 3px; background: #ebedf0; transition: transform 0.1s; }
.hm-cell.l1 { background: #c6e48b; }
.hm-cell.l2 { background: #7bc96f; }
.hm-cell.l3 { background: #239a3b; }
.hm-cell.l4 { background: #196127; }
.hm-cell.today { outline: 1.5px solid #0d0d0d; outline-offset: 1px; }
.hm-cell.hovered { transform: scale(1.22); }
.hm-foot { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-top: 8px; }
.hm-detail { display: flex; align-items: center; gap: 9px; font-size: 11.5px; color: #6b6b6b; min-height: 22px; }
.hm-detail b { color: #0d0d0d; font-weight: 600; }
.hm-status { padding: 2px 7px; border-radius: 999px; background: #f2f2f2; color: #8f8f8f; font-size: 10.5px; }
.hm-status.on { background: #e8f6ee; color: #0b7a55; }
.hm-legend { display: flex; align-items: center; gap: 4px; font-size: 10.5px; color: #8f8f8f; white-space: nowrap; }
.hm-swatch { display: inline-block; width: 11px; height: 11px; border-radius: 2px; background: #ebedf0; }
.hm-swatch.l1 { background: #c6e48b; }
.hm-swatch.l2 { background: #7bc96f; }
.hm-swatch.l3 { background: #239a3b; }
.hm-swatch.l4 { background: #196127; }
.hm-empty { margin-top: 12px; padding: 10px 12px; border-radius: 9px; background: #fafafa; font-size: 11.5px; color: #8f8f8f; line-height: 1.6; }
@media (max-width: 900px) {
  .personal-view { padding: 20px 14px 36px; }
  .pf-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .pf-card { padding: 16px 14px 14px; }
  .pf-card-head { flex-direction: column; }
  .hm-foot { align-items: flex-start; flex-direction: column; gap: 8px; }
}
</style>
