<script setup>
import { ref, computed, onMounted } from 'vue'
import { getAdminMonitoring } from '../api'

const loading = ref(true)
const error = ref('')
const data = ref(null)
const days = ref(30)
const rangeOptions = [
  { value: 7, label: '近 7 天' },
  { value: 30, label: '近 30 天' },
  { value: 90, label: '近 90 天' },
]

const daily = computed(() => data.value?.daily || [])
const maxCalls = computed(() => Math.max(1, ...daily.value.map((d) => d.calls || 0)))
const labelStep = computed(() => Math.max(1, Math.ceil(daily.value.length / 12)))
const ranges = computed(() => data.value?.range || null)
const allTime = computed(() => data.value?.all_time || null)
const currency = computed(() => data.value?.pricing?.currency || '¥')
const ZERO_CACHE = { hits: 0, misses: 0, total: 0, hit_rate: 0, exact_hits: 0, similarity_hits: 0, redis_hits: 0 }
const cacheRange = computed(() => data.value?.ai_cache?.range || ZERO_CACHE)
const cacheAll = computed(() => data.value?.ai_cache?.all_time || ZERO_CACHE)
const cacheTotal = computed(() => Number(cacheRange.value.hits || 0) + Number(cacheRange.value.misses || 0))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const r = await getAdminMonitoring(days.value)
    data.value = r.data
  } catch (e) {
    error.value = e.response?.data?.detail || e.message || '加载监控数据失败'
  } finally {
    loading.value = false
  }
}

function switchDays(value) {
  if (days.value === value) return
  days.value = value
  load()
}

function barHeight(count) {
  if (!count) return '0%'
  return Math.max(2, (count / maxCalls.value) * 100) + '%'
}

function barTitle(d) {
  return `${d.date} · 调用 ${d.calls} 次（成功 ${d.success_calls} / 失败 ${d.failed_calls}） · Tokens ${fmtNum(d.total_tokens)} · 估算成本 ${fmtCost(d.cost)}`
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString('zh-CN')
}

function fmtCost(n, cur) {
  const c = cur || currency.value
  const v = Number(n || 0)
  if (!v) return `${c}0.0000`
  if (v < 0.0001) return `${c}${v.toFixed(8)}`
  return `${c}${v.toFixed(4)}`
}

function fmtMs(ms) {
  const v = Number(ms || 0)
  if (v >= 1000) return (v / 1000).toFixed(2) + ' s'
  return Math.round(v) + ' ms'
}

function fmtPct(v) {
  const n = Number(v || 0)
  if (n === 100) return '100%'
  return n.toFixed(1) + '%'
}

onMounted(load)
</script>

<template>
  <div class="mon-view">
    <div class="mon-wrap">
      <div class="mon-head">
        <div class="mon-title-block">
          <div class="mon-topline">
            <span class="mon-eyebrow">PLATFORM MONITORING</span>
            <span class="mon-private">仅超级管理员可见</span>
          </div>
          <h2>平台监控与成本</h2>
          <p>统计平台对外部大模型与向量化接口的真实调用量、Token 用量、耗时和估算成本；仅初始超级管理员可查看，不保存提示词或回答内容。</p>
        </div>
        <div class="mon-actions">
          <div class="mon-range">
            <button v-for="r in rangeOptions" :key="r.value" :class="{ active: days === r.value }" :disabled="loading" @click="switchDays(r.value)">{{ r.label }}</button>
          </div>
          <button class="mon-refresh" :disabled="loading" @click="load">{{ loading ? '加载中…' : '↻ 刷新' }}</button>
        </div>
      </div>

      <div v-if="loading && !data" class="mon-state">正在加载平台调用数据…</div>
      <div v-else-if="error" class="mon-state err">
        <span>{{ error }}</span>
        <button class="mon-refresh" @click="load">重试</button>
      </div>
      <template v-else-if="data && allTime && ranges">
        <div v-if="!data.pricing.configured" class="pricing-tip">
          <b>成本单价尚未配置</b>：调用量、Token、耗时照常统计，但估算成本当前为 0。请在 <code>backend/.env</code> 填写
          <code>LLM_INPUT_PRICE_PER_MILLION</code>、<code>LLM_OUTPUT_PRICE_PER_MILLION</code>、<code>EMBEDDING_PRICE_PER_MILLION</code>（每百万 token 单价）并重启后端。
        </div>
        <div v-else class="pricing-line">
          成本按 <code>backend/.env</code> 当前配置的单价估算：输入 {{ currency }}{{ data.pricing.llm_input_price_per_million }} / 百万 token · 输出 {{ currency }}{{ data.pricing.llm_output_price_per_million }} / 百万 token · 向量化 {{ currency }}{{ data.pricing.embedding_price_per_million }} / 百万 token
        </div>

        <div class="mon-cards">
          <div class="mon-card">
            <span class="mon-card-label">累计调用量</span>
            <div class="mon-num">{{ fmtNum(allTime.calls_total) }}<small>次</small></div>
            <p>成功 {{ fmtNum(allTime.success_calls) }} · 失败 {{ fmtNum(allTime.failed_calls) }} · 成功率 {{ fmtPct(allTime.success_rate) }}</p>
          </div>
          <div class="mon-card">
            <span class="mon-card-label">累计 Token 用量</span>
            <div class="mon-num">{{ fmtNum(allTime.total_tokens) }}<small>tokens</small></div>
            <p>Prompt {{ fmtNum(allTime.prompt_tokens) }} · Completion {{ fmtNum(allTime.completion_tokens) }}</p>
          </div>
          <div class="mon-card">
            <span class="mon-card-label">估算总成本</span>
            <div class="mon-num cost">{{ fmtCost(allTime.cost) }}</div>
            <p>按配置单价估算 · 全部历史 · 币种 {{ currency }}</p>
          </div>
          <div class="mon-card">
            <span class="mon-card-label">覆盖用户数</span>
            <div class="mon-num">{{ fmtNum(allTime.users_count) }}<small>人</small></div>
            <p>有 API 调用记录的用户 · 平均耗时 {{ fmtMs(allTime.avg_duration_ms) }}</p>
          </div>
        </div>

        <div class="mon-range-stats">
          <div class="range-stat"><span>区间调用</span><b>{{ fmtNum(ranges.calls_total) }} 次</b></div>
          <div class="range-stat"><span>区间成功率</span><b>{{ fmtPct(ranges.success_rate) }}</b></div>
          <div class="range-stat"><span>Prompt Tokens</span><b>{{ fmtNum(ranges.prompt_tokens) }}</b></div>
          <div class="range-stat"><span>Completion Tokens</span><b>{{ fmtNum(ranges.completion_tokens) }}</b></div>
          <div class="range-stat"><span>平均耗时</span><b>{{ fmtMs(ranges.avg_duration_ms) }}</b></div>
          <div class="range-stat"><span>区间成本</span><b class="cost">{{ fmtCost(ranges.cost) }}</b></div>
        </div>
        <div v-if="ranges.estimated_events" class="mon-estimate-note">区间内有 {{ fmtNum(ranges.estimated_events) }} 次调用的 Token 为字符估算值（供应商未返回 usage），成本同样为估算。</div>

        <section class="mon-panel cache-panel">
          <div class="panel-title">
            <div>
              <h3>AI 回答缓存 <span class="cache-tag">命中即不调用 API</span></h3>
              <p>相似提问直接复用缓存回答，命中不产生外部 API 调用量与成本；统计覆盖启用真实模型且开启 AI 回答缓存时的查询。</p>
            </div>
            <span class="cache-range">近 {{ days }} 天</span>
          </div>
          <div class="cache-layout">
            <div class="cache-main">
              <span class="mon-card-label">AI 缓存命中率</span>
              <div class="cache-rate">{{ cacheTotal ? fmtPct(cacheRange.hit_rate) : '—' }}</div>
              <p class="cache-counts">命中 {{ fmtNum(cacheRange.hits) }} 次 / 查询 {{ fmtNum(cacheTotal) }} 次 <span>· 未命中 {{ fmtNum(cacheRange.misses) }} 次</span></p>
            </div>
            <div class="cache-side">
              <div class="cache-progress" :title="`命中 ${cacheRange.hits} 次 / 查询 ${cacheTotal} 次`">
                <div class="cache-progress-fill" :style="{ width: (cacheTotal ? Math.min(100, cacheRange.hit_rate) : 0) + '%' }"></div>
              </div>
              <div class="cache-kinds">
                <span><i class="k exact"></i>精确命中 <b>{{ fmtNum(cacheRange.exact_hits) }}</b></span>
                <span><i class="k similar"></i>相似命中 <b>{{ fmtNum(cacheRange.similarity_hits) }}</b></span>
                <span><i class="k redis"></i>Redis 命中 <b>{{ fmtNum(cacheRange.redis_hits) }}</b></span>
              </div>
              <div class="cache-alltime">全部历史：命中率 <b>{{ fmtPct(cacheAll.hit_rate) }}</b> · 命中 {{ fmtNum(cacheAll.hits) }} / 查询 {{ fmtNum(cacheAll.total) }} 次 · 减少外部调用 {{ fmtNum(cacheAll.hits) }} 次</div>
            </div>
          </div>
          <div v-if="!cacheTotal" class="mon-estimate-note cache-empty-note">近 {{ days }} 天暂无 AI 回答缓存查询记录。开启真实模型并提问后，相同/相似问题会复用缓存并在此显示命中率。</div>
        </section>

        <section class="mon-panel">
          <div class="panel-title">
            <div>
              <h3>每日调用量</h3>
              <p>{{ data.period.start_date }} 至 {{ data.period.end_date }} · 柱高为总调用次数，红色部分为失败请求 · 单日最高 {{ fmtNum(maxCalls) }} 次</p>
            </div>
            <div class="chart-legend"><span><i class="dot ok"></i>成功</span><span><i class="dot fail"></i>失败</span></div>
          </div>
          <div v-if="!daily.some((d) => d.calls)" class="mon-empty">近 {{ days }} 天暂无 API 调用记录。进行 AI 对话、组卷、AI 讲解、图谱抽取、题库 AI 整理或向量化后，这里会自动出现数据。</div>
          <div v-else class="chart-scroll">
            <div class="chart-bars" :style="{ minWidth: Math.max(560, daily.length * 8) + 'px' }">
              <div v-for="(d, i) in daily" :key="d.date" class="chart-col" :title="barTitle(d)">
                <div class="bar-stack">
                  <div v-if="d.failed_calls" class="bar fail" :style="{ height: barHeight(d.failed_calls) }"></div>
                  <div v-if="d.success_calls" class="bar ok" :style="{ height: barHeight(d.success_calls) }"></div>
                </div>
                <span class="bar-date" :class="{ show: i % labelStep === 0 || i === daily.length - 1 }">{{ d.date.slice(5) }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="mon-panel">
          <div class="panel-title">
            <div><h3>按场景 / 功能统计</h3><p>近 {{ days }} 天内每个业务功能的调用量、成功率、Token 消耗与估算成本</p></div>
          </div>
          <div v-if="!data.scenes.length" class="mon-empty">暂无场景调用数据。</div>
          <div v-else class="mon-table-wrap">
            <table class="mon-table">
              <thead><tr><th>场景</th><th class="num">调用量</th><th class="num">成功率</th><th class="num">Prompt</th><th class="num">Completion</th><th class="num">总 Tokens</th><th class="num">平均耗时</th><th class="num">估算成本</th></tr></thead>
              <tbody>
                <tr v-for="s in data.scenes" :key="s.scene">
                  <td><span class="scene-pill">{{ s.scene_label }}</span></td>
                  <td class="num"><b>{{ fmtNum(s.calls) }}</b><small v-if="s.failed_calls" class="fail-note">失败 {{ s.failed_calls }}</small></td>
                  <td class="num">{{ fmtPct(s.success_rate) }}</td>
                  <td class="num">{{ fmtNum(s.prompt_tokens) }}</td>
                  <td class="num">{{ fmtNum(s.completion_tokens) }}</td>
                  <td class="num"><b>{{ fmtNum(s.total_tokens) }}</b></td>
                  <td class="num">{{ fmtMs(s.avg_duration_ms) }}</td>
                  <td class="num cost">{{ fmtCost(s.cost) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <div class="mon-grid2">
          <section class="mon-panel">
            <div class="panel-title"><div><h3>调用用户排行</h3><p>近 {{ days }} 天内按调用次数排序（最多显示 20 人）</p></div></div>
            <div v-if="!data.users.length" class="mon-empty">暂无用户调用数据。</div>
            <div v-else class="mon-table-wrap">
              <table class="mon-table compact">
                <thead><tr><th>用户</th><th class="num">调用量</th><th class="num">Tokens</th><th class="num">估算成本</th></tr></thead>
                <tbody>
                  <tr v-for="u in data.users" :key="u.user_id || 'system'">
                    <td><b>{{ u.username }}</b></td>
                    <td class="num">{{ fmtNum(u.calls) }}</td>
                    <td class="num">{{ fmtNum(u.total_tokens) }}</td>
                    <td class="num cost">{{ fmtCost(u.cost) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section class="mon-panel">
            <div class="panel-title"><div><h3>调用类型</h3><p>近 {{ days }} 天按大模型 / 向量化接口拆分</p></div></div>
            <div v-if="!data.types.length" class="mon-empty">暂无调用类型数据。</div>
            <div v-else class="type-list">
              <div v-for="t in data.types" :key="t.call_type" class="type-row">
                <div class="type-name"><span class="type-dot" :class="t.call_type"></span><b>{{ t.type_label }}</b><small>{{ t.call_type === 'embedding' ? 'Embedding API' : 'Chat Completion API' }}</small></div>
                <div class="type-metrics"><span>{{ fmtNum(t.calls) }} 次</span><span>{{ fmtNum(t.total_tokens) }} tokens</span><b>{{ fmtCost(t.cost) }}</b></div>
              </div>
            </div>
            <div class="mon-meta">
              <span>当前模型：<code>{{ data.recent[0]?.model || '—' }}</code></span>
              <span>统计口径：每次外部 API 请求计 1 次调用；失败请求计入调用量但不计 Token/成本。</span>
            </div>
          </section>
        </div>

        <section class="mon-panel">
          <div class="panel-title">
            <div><h3>最近调用记录</h3><p>最近 50 条外部 API 调用元数据（不含提示词 / 回答内容）</p></div>
          </div>
          <div v-if="!data.recent.length" class="mon-empty">暂无调用记录。</div>
          <div v-else class="mon-table-wrap recent-wrap">
            <table class="mon-table recent-table">
              <thead><tr><th>时间</th><th>用户</th><th>场景</th><th>类型 / 模型</th><th class="num">Prompt</th><th class="num">Completion</th><th class="num">总 Tokens</th><th class="num">耗时</th><th>状态</th><th class="num">估算成本</th></tr></thead>
              <tbody>
                <tr v-for="r in data.recent" :key="r.id">
                  <td class="time">{{ r.ts }}</td>
                  <td>{{ r.username || '系统 / 未归因' }}</td>
                  <td>{{ r.scene_label }}</td>
                  <td><span class="type-tag" :class="r.call_type">{{ r.type_label }}</span><span class="model-name" :title="r.model">{{ r.model || '—' }}</span></td>
                  <td class="num">{{ fmtNum(r.prompt_tokens) }}</td>
                  <td class="num">{{ fmtNum(r.completion_tokens) }}</td>
                  <td class="num"><b>{{ r.estimated ? '≈' : '' }}{{ fmtNum(r.total_tokens) }}</b></td>
                  <td class="num">{{ fmtMs(r.duration_ms) }}</td>
                  <td><span class="call-status" :class="{ fail: !r.success }" :title="r.error || ''">{{ r.success ? '成功' : '失败' }}</span></td>
                  <td class="num cost">{{ fmtCost(r.cost, r.currency) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <div class="mon-foot">数据生成于 {{ data.generated_at }} · 仅超级管理员可访问此页面与接口 · 每次调用自动记录，刷新可获取最新数据</div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.mon-view { flex: 1; min-height: 0; overflow-y: auto; background: #f7f8fa; padding: 28px 30px 48px; box-sizing: border-box; }
.mon-wrap { max-width: 1240px; margin: 0 auto; }
.mon-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; margin-bottom: 18px; }
.mon-title-block { min-width: 0; }
.mon-topline { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.mon-eyebrow { font-size: 10.5px; letter-spacing: 0.16em; font-weight: 700; color: #8f8f8f; }
.mon-private { padding: 2px 8px; border-radius: 999px; background: #f1f5f9; color: #475569; font-size: 10.5px; font-weight: 600; }
.mon-head h2 { margin: 8px 0 6px; font-size: 24px; color: #0d0d0d; font-weight: 700; }
.mon-head p { margin: 0; font-size: 13px; color: #737373; line-height: 1.65; max-width: 720px; }
.mon-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; flex: none; }
.mon-range { display: inline-flex; padding: 3px; gap: 2px; background: #fff; border: 1px solid #e5e5e5; border-radius: 9px; }
.mon-range button { border: 0; background: transparent; padding: 5px 10px; border-radius: 7px; color: #737373; font-family: inherit; font-size: 12px; cursor: pointer; white-space: nowrap; }
.mon-range button.active { background: #0d0d0d; color: #fff; font-weight: 600; }
.mon-refresh { height: 32px; padding: 0 12px; border: 1px solid #e5e5e5; border-radius: 9px; background: #fff; color: #0d0d0d; font-family: inherit; font-size: 12px; cursor: pointer; white-space: nowrap; }
.mon-refresh:hover:not(:disabled) { background: #f4f4f4; }
.mon-refresh:disabled { opacity: 0.55; cursor: wait; }
.mon-state { padding: 48px 20px; text-align: center; color: #737373; font-size: 13px; background: #fff; border: 1px dashed #e5e5e5; border-radius: 16px; }
.mon-state.err { display: flex; flex-direction: column; align-items: center; gap: 12px; color: #b91c1c; }
.pricing-tip { padding: 12px 14px; border-radius: 11px; background: #fffbeb; border: 1px solid #fde68a; color: #854d0e; font-size: 12px; line-height: 1.7; margin-bottom: 14px; }
.pricing-tip code, .pricing-line code, .mon-meta code { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11px; background: rgba(0, 0, 0, 0.045); padding: 1px 4px; border-radius: 4px; }
.pricing-line { padding: 9px 13px; border-radius: 10px; background: #f0fdf4; border: 1px solid #bbf7d0; color: #166534; font-size: 11.5px; line-height: 1.6; margin-bottom: 14px; }
.mon-cards { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 12px; }
.mon-card { padding: 17px 18px; background: #fff; border: 1px solid #e8e8e8; border-radius: 16px; display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.mon-card-label { font-size: 12px; color: #737373; }
.mon-num { font-size: 26px; line-height: 1.25; font-weight: 750; color: #0d0d0d; letter-spacing: -0.02em; word-break: break-word; }
.mon-num.cost { color: #0f766e; }
.mon-num small { margin-left: 5px; font-size: 11.5px; color: #8f8f8f; font-weight: 500; letter-spacing: 0; }
.mon-card p { margin: 0; font-size: 10.5px; color: #8f8f8f; line-height: 1.6; }
.mon-range-stats { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); background: #fff; border: 1px solid #e8e8e8; border-radius: 14px; padding: 13px 6px; margin-bottom: 8px; }
.range-stat { padding: 0 12px; border-left: 1px solid #f0f0f0; display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.range-stat:first-child { border-left: 0; }
.range-stat span { font-size: 10.5px; color: #8f8f8f; }
.range-stat b { font-size: 13px; color: #0d0d0d; font-weight: 650; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.range-stat b.cost { color: #0f766e; }
.mon-estimate-note { margin: 0 0 13px; font-size: 10.5px; color: #92400e; line-height: 1.6; }
.cache-tag { display: inline-block; margin-left: 6px; padding: 2px 7px; border-radius: 999px; background: #ecfdf5; color: #0f766e; font-size: 10px; font-weight: 600; vertical-align: middle; }
.cache-range { flex: none; font-size: 11px; color: #8f8f8f; padding-top: 2px; white-space: nowrap; }
.cache-layout { display: flex; align-items: center; gap: 28px; }
.cache-main { flex: none; min-width: 205px; }
.cache-rate { margin: 4px 0 3px; font-size: 38px; line-height: 1.1; font-weight: 750; letter-spacing: -0.03em; color: #0d0d0d; font-variant-numeric: tabular-nums; }
.cache-counts { margin: 0; font-size: 11.5px; line-height: 1.6; color: #8f8f8f; }
.cache-counts span { color: #b0b0b0; }
.cache-side { flex: 1; min-width: 0; }
.cache-progress { height: 10px; background: #eef2f7; border-radius: 999px; overflow: hidden; }
.cache-progress-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, #34d399, #0f766e); transition: width 0.2s; }
.cache-kinds { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 11px; }
.cache-kinds span { display: inline-flex; align-items: center; gap: 5px; padding: 3px 8px; border-radius: 999px; background: #f7f8fa; font-size: 11px; color: #737373; }
.cache-kinds b { color: #0d0d0d; font-weight: 650; }
.cache-kinds .k { display: inline-block; width: 7px; height: 7px; border-radius: 50%; }
.k.exact { background: #22c55e; }
.k.similar { background: #2563eb; }
.k.redis { background: #f59e0b; }
.cache-alltime { margin-top: 9px; font-size: 11px; line-height: 1.65; color: #8f8f8f; }
.cache-alltime b { color: #0f766e; font-weight: 650; }
.cache-empty-note { margin-top: 11px; margin-bottom: 0; }
.mon-panel { padding: 19px 22px 20px; background: #fff; border: 1px solid #e8e8e8; border-radius: 18px; margin-bottom: 14px; min-width: 0; }
.panel-title { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; margin-bottom: 15px; }
.panel-title h3 { margin: 0 0 5px; font-size: 15px; color: #0d0d0d; font-weight: 650; }
.panel-title p { margin: 0; font-size: 11.5px; color: #8f8f8f; line-height: 1.6; }
.mon-empty { padding: 22px 14px; border-radius: 11px; background: #fafafa; font-size: 12px; color: #8f8f8f; line-height: 1.7; text-align: center; }
.chart-legend { display: flex; gap: 12px; align-items: center; font-size: 11px; color: #737373; white-space: nowrap; flex: none; }
.chart-legend span { display: inline-flex; align-items: center; gap: 5px; }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 2px; }
.dot.ok { background: #2563eb; }
.dot.fail { background: #f87171; }
.chart-scroll { overflow-x: auto; }
.chart-bars { display: flex; align-items: stretch; gap: 2px; padding-top: 4px; }
.chart-col { flex: 1; min-width: 4px; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; }
.bar-stack { width: 72%; max-width: 22px; height: 122px; display: flex; flex-direction: column; justify-content: flex-end; gap: 1px; }
.bar { border-radius: 2px 2px 0 0; }
.bar.ok { background: #2563eb; }
.bar.fail { background: #f87171; }
.bar-date { display: block; visibility: hidden; height: 18px; line-height: 18px; margin-top: 4px; font-size: 9px; color: #8f8f8f; white-space: nowrap; }
.bar-date.show { visibility: visible; }
.mon-table-wrap { overflow-x: auto; }
.mon-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mon-table th { padding: 8px 10px; text-align: left; font-size: 10.5px; font-weight: 600; color: #8f8f8f; white-space: nowrap; border-bottom: 1px solid #eeeeee; }
.mon-table td { padding: 10px 10px; border-bottom: 1px solid #f4f4f4; color: #333; vertical-align: middle; white-space: nowrap; }
.mon-table tbody tr:last-child td { border-bottom: 0; }
.mon-table .num { text-align: right; font-variant-numeric: tabular-nums; }
.mon-table .cost { color: #0f766e; font-weight: 600; }
.mon-table .time { color: #737373; font-size: 11px; }
.mon-table .model-name { display: inline-block; max-width: 170px; overflow: hidden; text-overflow: ellipsis; vertical-align: middle; font-size: 11px; color: #737373; margin-left: 5px; }
.fail-note { display: block; font-size: 9.5px; color: #b91c1c; margin-top: 2px; }
.scene-pill { display: inline-block; padding: 3px 8px; border-radius: 999px; background: #f1f5f9; color: #334155; font-size: 11px; font-weight: 600; }
.type-tag { display: inline-block; padding: 2px 6px; border-radius: 5px; font-size: 10px; font-weight: 600; }
.type-tag.llm { background: #eff6ff; color: #1d4ed8; }
.type-tag.embedding { background: #f0fdfa; color: #0f766e; }
.call-status { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 10.5px; background: #ecfdf5; color: #047857; }
.call-status.fail { background: #fef2f2; color: #b91c1c; cursor: help; }
.mon-grid2 { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr); gap: 14px; align-items: start; }
.mon-grid2 .mon-panel { margin-bottom: 0; }
.mon-panel + .mon-grid2, .mon-grid2 + .mon-panel { margin-top: 14px; }
.type-list { display: flex; flex-direction: column; gap: 8px; }
.type-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 11px 12px; border-radius: 11px; background: #fafafa; }
.type-name { display: flex; align-items: center; gap: 7px; }
.type-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.type-dot.llm { background: #2563eb; }
.type-dot.embedding { background: #14b8a6; }
.type-name b { font-size: 12.5px; }
.type-name small { font-size: 10px; color: #8f8f8f; }
.type-metrics { display: flex; align-items: center; gap: 9px; font-size: 11px; color: #737373; flex-wrap: wrap; justify-content: flex-end; }
.type-metrics b { color: #0f766e; font-size: 12px; }
.mon-meta { margin-top: 14px; padding-top: 11px; border-top: 1px solid #f0f0f0; display: flex; flex-direction: column; gap: 5px; font-size: 10.5px; line-height: 1.65; color: #8f8f8f; }
.mon-foot { margin-top: 2px; padding: 5px 2px; text-align: center; font-size: 10.5px; color: #9a9a9a; line-height: 1.6; }
@media (max-width: 1080px) {
  .mon-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .mon-range-stats { grid-template-columns: repeat(3, minmax(0, 1fr)); row-gap: 12px; }
  .range-stat:nth-child(4) { border-left: 0; }
  .mon-grid2 { grid-template-columns: 1fr; }
  .mon-grid2 .mon-panel { margin-bottom: 0; }
  .cache-layout { flex-direction: column; align-items: stretch; gap: 12px; }
  .cache-main { min-width: 0; }
  .cache-rate { font-size: 32px; }
}
@media (max-width: 700px) {
  .mon-view { padding: 18px 12px 36px; }
  .mon-head { flex-direction: column; }
  .mon-actions { justify-content: flex-start; }
  .mon-panel { padding: 15px 13px 16px; }
  .mon-head h2 { font-size: 21px; }
  .mon-num { font-size: 22px; }
  .mon-range-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .range-stat:nth-child(4) { border-left: 1px solid #f0f0f0; }
  .range-stat:nth-child(odd) { border-left: 0; }
  .panel-title { flex-direction: column; }
  .mon-table { min-width: 780px; }
  .mon-table.compact { min-width: 360px; }
  .recent-table { min-width: 980px; }
  .mon-meta { gap: 4px; }
}
</style>
