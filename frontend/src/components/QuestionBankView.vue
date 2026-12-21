<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  getQuestionBankStats, listQuestionBank, importQuestionBank, deleteQuestionBankSource,
} from '../api'

const LETTERS = ['A', 'B', 'C', 'D']

// ------------------------------------------------------------ 基础状态
const loading = ref(true)
const loadError = ref('')
const stats = ref({
  total_questions: 0, needs_review: 0, local_count: 0, ai_count: 0,
  source_count: 0, ai_calls_total: 0, ai_cache_hits_total: 0, parts: [], chapters: [],
})
const sources = ref([])

// 上传
const qFile = ref(null)
const sFile = ref(null)
const titleInput = ref('')
const useAi = ref(true)
const qInput = ref(null)
const sInput = ref(null)
const importing = ref(false)
const importError = ref('')
const lastMessage = ref('')
const lastReport = ref(null)
const lastDuplicate = ref(false)
const lastSourceId = ref('')

// 浏览
const filters = reactive({ part: '', chapter: '', search: '' })
const onlyReview = ref(false)
const page = ref(1)
const pageSize = 20
const total = ref(0)
const totalPages = ref(1)
const questions = ref([])
const loadingQuestions = ref(false)
const expanded = reactive({})
const browserRef = ref(null)
let searchTimer = null
let loadSeq = 0

// 删除/提示
const deleteTarget = ref(null)
const deleting = ref(false)
const toast = ref({ show: false, text: '', kind: 'ok' })
let toastTimer = null

const chapterOptions = computed(() =>
  (stats.value.chapters || []).filter((c) => !filters.part || c.part_code === filters.part),
)
const hasData = computed(() => (stats.value.total_questions || 0) > 0)
const canImport = computed(() => !!qFile.value && !!sFile.value && !importing.value)

// ------------------------------------------------------------ 工具
function errMsg(e) {
  return e?.response?.data?.detail || e?.message || '请求失败'
}

function showToast(text, kind = 'ok') {
  toast.value = { show: true, text, kind }
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value.show = false }, 4500)
}

function formatSize(bytes) {
  const n = Number(bytes) || 0
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB'
  if (n >= 1024) return (n / 1024).toFixed(0) + ' KB'
  return n + ' B'
}

function deriveTitle(filename) {
  const stem = String(filename || '').replace(/\.pdf$/i, '')
  const cleaned = stem.replace(/(题目册|题目|试题册|试题|题库|试卷).*$/, '').replace(/[ _\-·]+$/g, '').trim()
  return cleaned || stem
}

// ------------------------------------------------------------ 加载数据
async function loadStats() {
  loading.value = true
  loadError.value = ''
  try {
    const r = await getQuestionBankStats()
    stats.value = r.data.stats || stats.value
    sources.value = r.data.sources || []
  } catch (e) {
    loadError.value = '加载题库失败：' + errMsg(e)
  } finally {
    loading.value = false
  }
}

async function loadQuestions() {
  const seq = ++loadSeq
  loadingQuestions.value = true
  try {
    const params = { page: page.value, page_size: pageSize }
    if (filters.part) params.part_code = filters.part
    if (filters.chapter) params.chapter = filters.chapter
    if (filters.search.trim()) params.search = filters.search.trim()
    if (onlyReview.value) params.needs_review = true
    const r = await listQuestionBank(params)
    if (seq !== loadSeq) return
    questions.value = r.data.items || []
    total.value = r.data.total || 0
    totalPages.value = r.data.total_pages || 1
    if (page.value > totalPages.value) {
      page.value = totalPages.value
      await loadQuestions()
    }
  } catch (e) {
    if (seq === loadSeq) {
      questions.value = []
      total.value = 0
      totalPages.value = 1
      showToast('加载题目失败：' + errMsg(e), 'err')
    }
  } finally {
    if (seq === loadSeq) loadingQuestions.value = false
  }
}

async function reloadAll() {
  await loadStats()
  if (!loadError.value) await loadQuestions()
}

// ------------------------------------------------------------ 上传导入
function onPickFile(event, side) {
  const f = event.target.files && event.target.files[0]
  if (!f) return
  if (!/\.pdf$/i.test(f.name)) {
    showToast('请选择 PDF 文件', 'err')
    event.target.value = ''
    return
  }
  importError.value = ''
  if (side === 'question') {
    qFile.value = f
    if (!titleInput.value.trim()) titleInput.value = deriveTitle(f.name)
  } else {
    sFile.value = f
  }
}

async function handleImport() {
  if (!canImport.value) return
  importing.value = true
  importError.value = ''
  lastMessage.value = ''
  lastReport.value = null
  const fd = new FormData()
  fd.append('question_pdf', qFile.value)
  fd.append('solution_pdf', sFile.value)
  if (titleInput.value.trim()) fd.append('title', titleInput.value.trim())
  fd.append('use_ai', useAi.value ? 'true' : 'false')
  try {
    const r = await importQuestionBank(fd)
    const src = r.data.source || {}
    const rep = r.data.report || {}
    lastDuplicate.value = !!r.data.duplicate
    lastMessage.value = r.data.message || ''
    lastSourceId.value = src.id || ''
    lastReport.value = {
      ...rep,
      total_questions: src.total_questions ?? rep.total_questions ?? 0,
      local_count: src.local_count ?? rep.local_count ?? 0,
      ai_count: src.ai_count ?? rep.ai_count ?? 0,
      ai_calls: src.ai_calls ?? rep.ai_calls ?? 0,
      ai_cache_hits: src.ai_cache_hits ?? rep.ai_cache_hits ?? 0,
      needs_review_count: src.needs_review_count ?? rep.needs_review_count ?? 0,
    }
    qFile.value = null
    sFile.value = null
    titleInput.value = ''
    if (qInput.value) qInput.value.value = ''
    if (sInput.value) sInput.value.value = ''
    stats.value = r.data.stats || stats.value
    try {
      const sr = await getQuestionBankStats()
      sources.value = sr.data.sources || []
    } catch (e) { /* ignore */ }
    // 新导入后回到全部题目第一页
    filters.part = ''
    filters.chapter = ''
    filters.search = ''
    onlyReview.value = false
    page.value = 1
    for (const k of Object.keys(expanded)) delete expanded[k]
    await loadQuestions()
    showToast(r.data.duplicate ? '该试卷已在题库中，无需重复导入' : '题目识别整理完成，已加入题库')
  } catch (e) {
    importError.value = '导入失败：' + errMsg(e)
  } finally {
    importing.value = false
  }
}

// ------------------------------------------------------------ 筛选 / 分页 / 展开
function changePart(code) {
  filters.part = code
  if (code === '' || (filters.chapter && !filters.chapter.startsWith(code + ':'))) filters.chapter = ''
}

watch(() => filters.search, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { page.value = 1; loadQuestions() }, 350)
})
watch([() => filters.part, () => filters.chapter, onlyReview], () => { page.value = 1; loadQuestions() })

function goPage(n) {
  const target = Math.min(Math.max(1, n), totalPages.value)
  if (target === page.value) return
  page.value = target
  loadQuestions()
  nextTick(() => browserRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}

function toggleExpanded(id) {
  expanded[id] = !expanded[id]
}

function answerHas(q, letter) {
  const ans = String(q.answer || '').trim()
  if (!ans) return false
  if (/^[A-D](?:、[A-D])*$/.test(ans)) return ans.split('、').includes(letter)
  if (/[①-⑳]/.test(ans)) return new RegExp('[①-⑳]\\s*' + letter).test(ans)
  return ans === letter
}

// ------------------------------------------------------------ 删除来源
async function doDeleteSource() {
  const src = deleteTarget.value
  if (!src || deleting.value) return
  deleting.value = true
  try {
    const r = await deleteQuestionBankSource(src.id)
    stats.value = r.data.stats || stats.value
    sources.value = r.data.sources || []
    deleteTarget.value = null
    if (lastSourceId.value === src.id) {
      lastReport.value = null
      lastMessage.value = ''
      lastSourceId.value = ''
    }
    if (filters.part && !(stats.value.parts || []).some((p) => p.part_code === filters.part)) filters.part = ''
    if (filters.chapter && !(stats.value.chapters || []).some((c) => c.chapter_uid === filters.chapter)) filters.chapter = ''
    page.value = 1
    await loadQuestions()
    showToast('已删除来源及其题目（AI 缓存的通用整理结果仍保留，后续可复用）')
  } catch (e) {
    showToast('删除失败：' + errMsg(e), 'err')
  } finally {
    deleting.value = false
  }
}

onMounted(async () => {
  await reloadAll()
})

onBeforeUnmount(() => {
  clearTimeout(searchTimer)
  clearTimeout(toastTimer)
})
</script>

<template>
  <div class="qb-view">
    <div v-if="loading && !hasData && !sources.length" class="qb-center">
      <span class="spinner"></span><span>正在加载题目仓库…</span>
    </div>

    <div v-else-if="loadError" class="qb-center">
      <div class="qb-error-box">
        <div>{{ loadError }}</div>
        <button class="btn primary" @click="reloadAll">重新加载</button>
      </div>
    </div>

    <div v-else class="qb-scroll">
      <!-- Hero -->
      <div class="qb-hero">
        <div>
          <h2>题目仓库</h2>
          <p>上传「题目册 PDF + 对应解析册 PDF」，自动按题号一一配对并整理为结构化题目；本地规则优先，AI 只整理极少数异常题。</p>
        </div>
        <div class="hero-pills">
          <span class="hero-pill">PDF 题目 + 解析</span>
          <span class="hero-pill">题号自动配对</span>
          <span class="hero-pill">本地规则优先</span>
          <span class="hero-pill accent">AI 批量兜底 · 缓存复用</span>
        </div>
      </div>

      <!-- 统计 -->
      <div class="stat-grid">
        <div class="stat-card total">
          <span class="stat-ico">题</span>
          <div><div class="stat-num">{{ stats.total_questions }}</div><div class="stat-label">题库总题量</div><div class="stat-sub">结构化并匹配解析</div></div>
        </div>
        <div class="stat-card local">
          <span class="stat-ico">本</span>
          <div><div class="stat-num">{{ stats.local_count }}</div><div class="stat-label">本地规则解析</div><div class="stat-sub">零 AI 调用完成</div></div>
        </div>
        <div class="stat-card ai">
          <span class="stat-ico">AI</span>
          <div><div class="stat-num">{{ stats.ai_count }}</div><div class="stat-label">AI 整理题目</div><div class="stat-sub">累计调用 {{ stats.ai_calls_total }} 次 · 缓存命中 {{ stats.ai_cache_hits_total }}</div></div>
        </div>
        <div class="stat-card review" :class="{ warn: stats.needs_review > 0 }">
          <span class="stat-ico">核</span>
          <div><div class="stat-num">{{ stats.needs_review }}</div><div class="stat-label">需人工核对</div><div class="stat-sub">图片选项 / 无详细解析</div></div>
        </div>
        <div class="stat-card source">
          <span class="stat-ico">卷</span>
          <div><div class="stat-num">{{ stats.source_count }}</div><div class="stat-label">已导入来源</div><div class="stat-sub">份题目 + 解析 PDF 组合</div></div>
        </div>
      </div>

      <div class="top-grid">
        <!-- 上传 -->
        <section class="upload-card">
          <div class="card-head">
            <div>
              <h3>上传题目与解析</h3>
              <p>请同时选择对应的两份 PDF：题目册（含题干、选项）与解析册（含答案、解析）。</p>
            </div>
            <span class="card-badge">省 AI 模式</span>
          </div>

          <div class="file-grid">
            <label class="file-box" :class="{ has: qFile }">
              <input ref="qInput" class="file-input" type="file" accept=".pdf,application/pdf" data-side="question" @change="onPickFile($event, 'question')" />
              <span class="file-badge q">题</span>
              <span class="file-info">
                <strong>{{ qFile ? qFile.name : '题目册 PDF' }}</strong>
                <small>{{ qFile ? formatSize(qFile.size) + ' · 点击更换' : '点击选择 · 题干 / 选项' }}</small>
              </span>
            </label>
            <label class="file-box" :class="{ has: sFile }">
              <input ref="sInput" class="file-input" type="file" accept=".pdf,application/pdf" data-side="solution" @change="onPickFile($event, 'solution')" />
              <span class="file-badge a">析</span>
              <span class="file-info">
                <strong>{{ sFile ? sFile.name : '对应解析册 PDF' }}</strong>
                <small>{{ sFile ? formatSize(sFile.size) + ' · 点击更换' : '点击选择 · 答案 / 解析' }}</small>
              </span>
            </label>
          </div>

          <div class="upload-row">
            <div class="field grow">
              <label for="qb-title">来源名称（可选）</label>
              <input id="qb-title" v-model="titleInput" class="qb-input" type="text" maxlength="80" placeholder="例如：relax 1000题；默认取题目文件名" />
            </div>
            <button class="btn primary big import-btn" :disabled="!canImport" @click="handleImport">
              <span v-if="importing" class="spinner small"></span>{{ importing ? '正在识别并整理…' : '上传并识别入库' }}
            </button>
          </div>

          <label class="ai-option">
            <input v-model="useAi" type="checkbox" />
            <span class="ai-option-text">
              <strong>异常题允许 AI 批量整理</strong>
              <small>只有本地无法拆分的少数题才会调用大模型（按批发送并缓存）；像 Relax 这类题号、选项规范的 PDF 几乎零调用。</small>
            </span>
          </label>

          <div v-if="importing" class="import-progress">
            <span class="spinner"></span>
            <div>
              <div class="ip-title">正在上传并识别题目 PDF / 解析 PDF…</div>
              <div class="ip-sub">本地逐页抽取文本 → 按部分/章节/题号一一配对 → 本地拆分题干、选项、答案、解析 → 仅异常题批量 AI 整理。大文件（数百页）约需 20~60 秒，请勿关闭页面。</div>
            </div>
          </div>
          <div v-if="importError" class="import-error">{{ importError }}</div>
        </section>

        <!-- 已导入来源 -->
        <section class="sources-card">
          <div class="sources-head">
            <h3>已导入试卷</h3>
            <span>{{ sources.length }} 份</span>
          </div>
          <div v-if="!sources.length" class="sources-empty">
            <div class="empty-ico">卷</div>
            <p>还没有导入任何题库来源</p>
            <small>上传一份题目册 PDF 和它的解析册 PDF 即可自动建立题库</small>
          </div>
          <div v-for="s in sources" :key="s.id" class="source-item">
            <div class="src-top">
              <strong>{{ s.title }}</strong>
              <button class="src-del" title="删除该来源及题目" @click="deleteTarget = s">✕</button>
            </div>
            <div class="src-files">
              <span title="题目文件">题 · {{ s.question_filename }}</span>
              <span title="解析文件">析 · {{ s.solution_filename }}</span>
            </div>
            <div class="src-meta">
              <span class="src-chip total">{{ s.total_questions }} 题</span>
              <span class="src-chip">本地 {{ s.local_count }}</span>
              <span v-if="s.ai_count" class="src-chip ai">AI {{ s.ai_count }}</span>
              <span v-if="s.needs_review_count" class="src-chip warn">待核对 {{ s.needs_review_count }}</span>
              <span class="src-chip">AI 调用 {{ s.ai_calls }} 次</span>
              <span v-if="s.ai_cache_hits" class="src-chip cache">缓存命中 {{ s.ai_cache_hits }}</span>
            </div>
            <div class="src-time">导入时间 {{ s.created_at }} · 配对成功 {{ s.stats?.matched_pairs ?? s.total_questions }} 题</div>
          </div>
        </section>
      </div>

      <!-- 导入报告 -->
      <section v-if="lastReport" class="report-card" :class="{ duplicate: lastDuplicate }">
        <div class="report-head">
          <strong>{{ lastDuplicate ? '已存在相同试卷' : '识别整理完成' }}</strong>
          <span>{{ lastMessage }}</span>
        </div>
        <div class="report-grid">
          <div><span>配对题数</span><b>{{ lastReport.matched_pairs ?? lastReport.total_questions }} 题</b></div>
          <div><span>本地规则解析</span><b class="ok">{{ lastReport.local_count }} 题</b></div>
          <div><span>AI 整理</span><b class="purple">{{ lastReport.ai_count }} 题</b></div>
          <div><span>AI 调用次数</span><b>{{ lastReport.ai_calls }} 次</b></div>
          <div><span>AI 缓存命中</span><b>{{ lastReport.ai_cache_hits }} 题</b></div>
          <div><span>需人工核对</span><b :class="{ warn: lastReport.needs_review_count > 0 }">{{ lastReport.needs_review_count }} 题</b></div>
          <div v-if="lastReport.duration_seconds"><span>解析耗时</span><b>{{ lastReport.duration_seconds }} 秒</b></div>
          <div v-if="lastReport.unmatched_questions"><span>未匹配题目</span><b class="warn">{{ lastReport.unmatched_questions }} 题</b></div>
        </div>
        <ul v-if="lastReport.warnings && lastReport.warnings.length" class="report-warnings">
          <li v-for="(w, i) in lastReport.warnings" :key="i">{{ w }}</li>
        </ul>
        <div class="report-tip">
          <template v-if="lastReport.local_count > 0 && lastReport.ai_count === 0 && lastReport.ai_calls === 0">
            本次全部题目均由本地规则直接整理，未消耗任何 AI 调用。
          </template>
          <template v-else>
            本地规则已完成 {{ lastReport.local_count }} 题；仅 {{ lastReport.ai_count }} 题通过 AI 批量整理，实际调用大模型 {{ lastReport.ai_calls }} 次（其余命中缓存）。
          </template>
        </div>
      </section>

      <!-- 题目浏览 -->
      <section ref="browserRef" class="browser-card">
        <div class="browser-head">
          <div>
            <h3>题目浏览</h3>
            <p>共找到 <b>{{ total }}</b> 题<span v-if="stats.needs_review > 0"> · 题库中 {{ stats.needs_review }} 题需人工核对</span></p>
          </div>
          <div class="part-tabs">
            <button class="part-tab" :class="{ active: filters.part === '' }" @click="changePart('')">全部 <b>{{ stats.total_questions }}</b></button>
            <button
              v-for="p in stats.parts" :key="p.part_code" class="part-tab"
              :class="[{ active: filters.part === p.part_code }, 'pt-' + p.part_code]"
              @click="changePart(p.part_code)"
            >{{ p.part_name }} <b>{{ p.count }}</b></button>
          </div>
        </div>

        <div class="browser-tools">
          <select v-model="filters.chapter" class="qb-select" aria-label="章节筛选">
            <option value="">全部章节</option>
            <option v-for="c in chapterOptions" :key="c.chapter_uid" :value="c.chapter_uid">第{{ c.chapter_key }}章 {{ c.chapter_title }}（{{ c.count }} 题）</option>
          </select>
          <input v-model="filters.search" class="qb-input grow" type="text" placeholder="搜索题干 / 选项 / 解析 / 答案…" />
          <label class="review-toggle">
            <input v-model="onlyReview" type="checkbox" /> 仅看需人工核对（{{ stats.needs_review }}）
          </label>
        </div>

        <div v-if="loadingQuestions" class="browser-state"><span class="spinner"></span>正在加载题目…</div>
        <div v-else-if="!hasData && !filters.search && !filters.part && !onlyReview" class="browser-state empty">
          <div class="empty-big">题库还是空的</div>
          <p>先在上方上传题目册 PDF 和对应解析册 PDF，系统会自动识别整理成可检索的题目。</p>
        </div>
        <div v-else-if="!questions.length" class="browser-state empty">
          <div class="empty-big">没有符合条件的题目</div>
          <p>可以试试清空搜索词、切换部分/章节，或取消「仅看需人工核对」。</p>
          <button class="btn small" @click="filters.search = ''; filters.chapter = ''; filters.part = ''; onlyReview = false">重置筛选</button>
        </div>
        <div v-else class="q-list">
          <article v-for="q in questions" :key="q.id" class="q-card" :class="{ review: q.needs_review }">
            <div class="q-head">
              <span class="q-index">#{{ q.number }}</span>
              <span class="q-chapter">{{ q.part_name }} · 第 {{ q.chapter_key }} 章 {{ q.chapter_title }}</span>
              <span class="q-spacer"></span>
              <span v-if="q.needs_review" class="q-flag warn">需人工核对</span>
              <span v-if="q.origin === 'ai'" class="q-flag ai">AI 整理</span>
              <span v-else class="q-flag local">本地解析</span>
            </div>
            <div class="q-stem">{{ q.stem }}</div>
            <div v-if="q.options && q.options.length" class="q-options">
              <div v-for="(opt, oi) in q.options" :key="oi" class="q-opt" :class="{ correct: answerHas(q, LETTERS[oi]) }">
                <span class="q-opt-key">{{ LETTERS[oi] }}</span>
                <span class="q-opt-text" :class="{ missing: !opt }">{{ opt || '（原题此处可能为图片/公式，PDF 文本层未能提取）' }}</span>
                <span v-if="answerHas(q, LETTERS[oi])" class="q-ans-flag">答案</span>
              </div>
            </div>
            <div v-else class="q-options-missing">
              未能从 PDF 中提取选项内容（可能为图片或特殊版式）。可重新上传并启用「异常题允许 AI 批量整理」，或对照原始 PDF 人工补充。
            </div>
            <div class="q-answer-bar">
              <span class="q-answer">答案：<b>{{ q.answer || '未识别' }}</b></span>
              <span v-if="q.needs_review" class="q-review-note">建议对照原 PDF 核对</span>
              <span class="q-spacer"></span>
              <button class="q-toggle" @click="toggleExpanded(q.id)">{{ expanded[q.id] ? '收起解析 ▲' : '查看解析 ▼' }}</button>
            </div>
            <div v-if="expanded[q.id]" class="q-explanation">
              <div class="q-exp-title">解析</div>
              <div class="q-exp-text">{{ q.explanation || '原解析册未提供该题的详细解析。' }}</div>
            </div>
          </article>

          <div class="pager">
            <button class="btn small" :disabled="page <= 1" @click="goPage(1)">« 首页</button>
            <button class="btn small" :disabled="page <= 1" @click="goPage(page - 1)">‹ 上一页</button>
            <span class="pager-info">第 <b>{{ page }}</b> / {{ totalPages }} 页 · 共 {{ total }} 题</span>
            <button class="btn small" :disabled="page >= totalPages" @click="goPage(page + 1)">下一页 ›</button>
            <button class="btn small" :disabled="page >= totalPages" @click="goPage(totalPages)">末页 »</button>
          </div>
        </div>
      </section>
    </div>

    <!-- Toast -->
    <div class="toast-wrap">
      <transition name="toast">
        <div v-if="toast.show" class="toast" :class="toast.kind">{{ toast.text }}</div>
      </transition>
    </div>

    <!-- 删除确认 -->
    <div v-if="deleteTarget" class="qb-overlay" @click.self="deleteTarget = null">
      <div class="qb-modal">
        <h3>删除题库来源？</h3>
        <p>将删除「<b>{{ deleteTarget.title }}</b>」以及从这份 PDF 对解析入库的 <b>{{ deleteTarget.total_questions }}</b> 道题目，且不可恢复。原始 PDF 文件不会被删除；AI 缓存会保留以便复用。</p>
        <div class="modal-actions">
          <button class="btn" :disabled="deleting" @click="deleteTarget = null">取消</button>
          <button class="btn danger-solid" :disabled="deleting" @click="doDeleteSource">{{ deleting ? '正在删除…' : '确定删除' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.qb-view {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #f4f6fa;
}
.qb-center {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #64748b;
  font-size: 13.5px;
  padding: 30px;
}
.qb-error-box {
  display: flex; flex-direction: column; align-items: center; gap: 14px;
  background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 24px 30px;
  color: #b91c1c; line-height: 1.7;
}
.qb-scroll { flex: 1; overflow-y: auto; padding: 22px 26px 44px; }

/* 通用按钮 */
.btn {
  height: 34px; padding: 0 14px; border: 1px solid #dbe0e7; background: #fff; color: #334155;
  border-radius: 9px; font-size: 13px; font-family: inherit; cursor: pointer; white-space: nowrap;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  transition: background 0.15s, border-color 0.15s;
}
.btn:hover:not(:disabled) { background: #f1f5f9; border-color: #cbd5e1; }
.btn:disabled { opacity: 0.48; cursor: not-allowed; }
.btn.primary { background: linear-gradient(135deg, #3b82f6, #2563eb); border-color: transparent; color: #fff; font-weight: 600; }
.btn.primary:hover:not(:disabled) { background: linear-gradient(135deg, #2f74ec, #1d4ed8); }
.btn.big { height: 42px; padding: 0 22px; font-size: 14px; border-radius: 11px; }
.btn.small { height: 29px; padding: 0 10px; font-size: 12px; border-radius: 8px; }
.btn.danger-solid { background: #dc2626; border-color: transparent; color: #fff; font-weight: 600; }
.btn.danger-solid:hover:not(:disabled) { background: #b91c1c; }
.spinner {
  width: 18px; height: 18px; border-radius: 50%; border: 2.5px solid #dbeafe; border-top-color: #2563eb;
  animation: spin 0.8s linear infinite; display: inline-block; flex: none;
}
.spinner.small { width: 14px; height: 14px; border-width: 2px; }
@keyframes spin { to { transform: rotate(360deg); } }

/* Hero */
.qb-hero {
  display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 15px;
}
.qb-hero h2 { margin: 0 0 6px; font-size: 22px; color: #0f172a; }
.qb-hero p { margin: 0; font-size: 13px; color: #64748b; line-height: 1.65; max-width: 760px; }
.hero-pills { display: flex; flex-wrap: wrap; gap: 6px; }
.hero-pill { font-size: 11.5px; color: #475569; background: #fff; border: 1px solid #e2e8f0; padding: 4px 10px; border-radius: 999px; }
.hero-pill.accent { color: #1d4ed8; background: #eff6ff; border-color: #bfdbfe; font-weight: 600; }

/* 统计卡片 */
.stat-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-bottom: 14px; }
.stat-card {
  display: flex; align-items: center; gap: 11px; padding: 12px 13px; background: #fff;
  border: 1px solid #e6eaf1; border-radius: 13px; box-shadow: 0 3px 10px rgba(15, 23, 42, 0.03); min-width: 0;
}
.stat-ico {
  flex: none; width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center;
  font-size: 12px; font-weight: 800; color: #fff; background: linear-gradient(135deg, #60a5fa, #2563eb);
}
.stat-card.local .stat-ico { background: linear-gradient(135deg, #34d399, #059669); font-size: 13px; }
.stat-card.ai .stat-ico { background: linear-gradient(135deg, #a78bfa, #7c3aed); font-size: 11px; }
.stat-card.review .stat-ico { background: linear-gradient(135deg, #94a3b8, #64748b); font-size: 13px; }
.stat-card.review.warn { border-color: #fde68a; background: #fffdf5; }
.stat-card.review.warn .stat-ico { background: linear-gradient(135deg, #fbbf24, #d97706); }
.stat-card.source .stat-ico { background: linear-gradient(135deg, #38bdf8, #0284c7); font-size: 13px; }
.stat-num { font-size: 21px; font-weight: 800; color: #0f172a; line-height: 1.15; }
.stat-label { font-size: 12px; color: #475569; font-weight: 600; margin-top: 1px; }
.stat-sub { font-size: 10.5px; color: #94a3b8; margin-top: 2px; line-height: 1.4; }

.top-grid { display: grid; grid-template-columns: minmax(0, 1.75fr) minmax(290px, 1fr); gap: 14px; align-items: start; }
.upload-card, .sources-card, .report-card, .browser-card {
  background: #fff; border: 1px solid #e6eaf1; border-radius: 15px; box-shadow: 0 3px 14px rgba(15, 23, 42, 0.04);
}
.upload-card { padding: 18px 20px 17px; }
.card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 13px; }
.card-head h3 { margin: 0 0 4px; font-size: 15.5px; color: #0f172a; }
.card-head p { margin: 0; font-size: 12px; color: #64748b; line-height: 1.6; }
.card-badge { flex: none; font-size: 11px; font-weight: 600; color: #047857; background: #ecfdf5; border: 1px solid #a7f3d0; padding: 2px 9px; border-radius: 999px; }
.file-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.file-box {
  display: flex; align-items: center; gap: 10px; padding: 11px 12px; min-width: 0;
  border: 1.5px dashed #cbd5e1; border-radius: 12px; background: #fafbfc; cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.file-box:hover { border-color: #60a5fa; background: #f8fbff; }
.file-box.has { border-style: solid; border-color: #93c5fd; background: #eff6ff; }
.file-input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.file-badge {
  flex: none; width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center;
  font-size: 13px; font-weight: 800; color: #fff; background: linear-gradient(135deg, #60a5fa, #2563eb);
}
.file-badge.a { background: linear-gradient(135deg, #34d399, #059669); }
.file-info { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.file-info strong { font-size: 12.5px; color: #1e293b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.file-info small { font-size: 11px; color: #94a3b8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.upload-row { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-top: 12px; }
.field { display: flex; flex-direction: column; gap: 4px; }
.field.grow { flex: 1; min-width: 190px; }
.field label { font-size: 11.5px; color: #64748b; }
.qb-input {
  height: 34px; padding: 0 11px; border: 1px solid #dbe0e7; border-radius: 9px; background: #fafbfc;
  font: inherit; font-size: 12.5px; color: #1f2329; outline: none; box-sizing: border-box; min-width: 0;
}
.qb-input:focus { border-color: #60a5fa; background: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.qb-input.grow { flex: 1; }
.import-btn { min-width: 176px; }
.ai-option { display: flex; align-items: flex-start; gap: 8px; margin-top: 12px; padding: 9px 11px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 10px; cursor: pointer; }
.ai-option input { accent-color: #2563eb; margin: 2px 0 0; flex: none; }
.ai-option-text { display: flex; flex-direction: column; gap: 2px; }
.ai-option-text strong { font-size: 12px; color: #334155; }
.ai-option-text small { font-size: 11px; color: #94a3b8; line-height: 1.55; }
.import-progress { display: flex; align-items: center; gap: 11px; margin-top: 11px; padding: 11px 13px; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 11px; }
.import-progress .spinner { width: 20px; height: 20px; border-width: 3px; }
.ip-title { font-size: 13px; font-weight: 600; color: #1d4ed8; margin-bottom: 2px; }
.ip-sub { font-size: 11.5px; color: #3b82f6; line-height: 1.6; }
.import-error { margin-top: 10px; font-size: 12.5px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 10px; padding: 9px 12px; line-height: 1.65; }

/* 来源列表 */
.sources-card { padding: 16px 16px 12px; max-height: 420px; overflow-y: auto; }
.sources-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.sources-head h3 { margin: 0; font-size: 14.5px; color: #0f172a; }
.sources-head span { font-size: 11px; color: #64748b; background: #f1f5f9; border-radius: 999px; padding: 2px 9px; }
.sources-empty { display: flex; flex-direction: column; align-items: center; text-align: center; padding: 22px 10px 16px; }
.empty-ico { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; font-size: 15px; font-weight: 800; color: #94a3b8; background: #f1f5f9; margin-bottom: 9px; }
.sources-empty p { margin: 0 0 4px; font-size: 12.5px; color: #64748b; }
.sources-empty small { font-size: 11px; color: #94a3b8; line-height: 1.6; }
.source-item { padding: 11px 2px 10px; border-top: 1px solid #f1f5f9; }
.source-item:first-of-type { border-top: 0; }
.src-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.src-top strong { font-size: 13px; color: #1e293b; line-height: 1.45; word-break: break-word; }
.src-del { flex: none; width: 22px; height: 22px; border: 0; border-radius: 6px; background: transparent; color: #94a3b8; cursor: pointer; font-size: 12px; }
.src-del:hover { background: #fef2f2; color: #dc2626; }
.src-files { display: flex; flex-direction: column; gap: 1px; margin-top: 4px; }
.src-files span { font-size: 10.5px; color: #94a3b8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.src-meta { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
.src-chip { font-size: 10.5px; color: #475569; background: #f1f5f9; padding: 1px 7px; border-radius: 999px; white-space: nowrap; }
.src-chip.total { color: #1d4ed8; background: #eff6ff; font-weight: 600; }
.src-chip.ai { color: #6d28d9; background: #f5f3ff; }
.src-chip.warn { color: #b45309; background: #fffbeb; }
.src-chip.cache { color: #047857; background: #ecfdf5; }
.src-time { margin-top: 5px; font-size: 10.5px; color: #b0bac7; line-height: 1.5; }

/* 报告 */
.report-card { margin-top: 13px; padding: 14px 18px 13px; border-color: #bbf7d0; background: #f7fefb; }
.report-card.duplicate { border-color: #fde68a; background: #fffdf5; }
.report-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; margin-bottom: 9px; }
.report-head strong { font-size: 13.5px; color: #047857; }
.report-card.duplicate .report-head strong { color: #b45309; }
.report-head span { font-size: 12px; color: #64748b; }
.report-grid { display: flex; flex-wrap: wrap; gap: 8px 10px; }
.report-grid div { display: flex; flex-direction: column; gap: 1px; padding: 7px 12px; background: #fff; border: 1px solid #d1fae5; border-radius: 9px; min-width: 92px; }
.report-grid span { font-size: 10.5px; color: #94a3b8; }
.report-grid b { font-size: 14px; color: #1e293b; }
.report-grid b.ok { color: #059669; }
.report-grid b.purple { color: #7c3aed; }
.report-grid b.warn { color: #b45309; }
.report-warnings { margin: 9px 0 0; padding-left: 18px; color: #b45309; font-size: 12px; line-height: 1.7; }
.report-tip { margin-top: 9px; font-size: 11.5px; color: #64748b; line-height: 1.65; }

/* 题目浏览 */
.browser-card { margin-top: 15px; padding: 18px 20px 20px; }
.browser-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.browser-head h3 { margin: 0 0 4px; font-size: 16px; color: #0f172a; }
.browser-head p { margin: 0; font-size: 12px; color: #64748b; }
.browser-head p b { color: #1d4ed8; }
.part-tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.part-tab {
  height: 30px; padding: 0 11px; border: 1px solid #dbe0e7; border-radius: 999px; background: #fff;
  color: #475569; font-size: 12px; font-family: inherit; cursor: pointer; white-space: nowrap;
}
.part-tab b { font-weight: 700; margin-left: 2px; color: #64748b; }
.part-tab:hover { border-color: #93c5fd; color: #1d4ed8; }
.part-tab.active { background: #2563eb; border-color: #2563eb; color: #fff; font-weight: 600; }
.part-tab.active b { color: #dbeafe; }
.browser-tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 10px 12px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 11px; margin-bottom: 12px; }
.qb-select { height: 34px; padding: 0 9px; border: 1px solid #dbe0e7; border-radius: 9px; background: #fff; font: inherit; font-size: 12.5px; color: #334155; outline: none; max-width: 100%; }
.review-toggle { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: #64748b; white-space: nowrap; cursor: pointer; }
.review-toggle input { accent-color: #d97706; }
.browser-state { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 38px 16px; color: #64748b; font-size: 13px; text-align: center; line-height: 1.7; }
.browser-state.empty { border: 1px dashed #dbe0e7; border-radius: 12px; background: #fbfcfd; }
.empty-big { font-size: 15px; font-weight: 700; color: #334155; }
.browser-state p { margin: 0 0 4px; font-size: 12.5px; color: #94a3b8; max-width: 520px; }

.q-list { display: flex; flex-direction: column; gap: 10px; }
.q-card { border: 1px solid #e6eaf1; border-left: 4px solid #93c5fd; border-radius: 12px; padding: 13px 16px 11px; background: #fff; transition: box-shadow 0.15s; }
.q-card:hover { box-shadow: 0 3px 12px rgba(15, 23, 42, 0.06); }
.q-card.review { border-left-color: #f59e0b; background: #fffefa; }
.q-head { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }
.q-index { font-size: 12.5px; font-weight: 800; color: #1d4ed8; background: #eff6ff; border-radius: 6px; padding: 1px 7px; }
.q-chapter { font-size: 11.5px; color: #64748b; }
.q-spacer { flex: 1; }
.q-flag { font-size: 10.5px; padding: 1px 7px; border-radius: 999px; white-space: nowrap; font-weight: 500; }
.q-flag.local { color: #047857; background: #ecfdf5; }
.q-flag.ai { color: #6d28d9; background: #f5f3ff; }
.q-flag.warn { color: #b45309; background: #fffbeb; border: 1px solid #fde68a; }
.q-stem { font-size: 13.5px; font-weight: 600; color: #1e293b; line-height: 1.78; white-space: pre-wrap; word-break: break-word; margin-bottom: 9px; }
.q-options { display: flex; flex-direction: column; gap: 5px; }
.q-opt { display: flex; align-items: flex-start; gap: 8px; padding: 6px 9px; border: 1px solid #e8edf4; border-radius: 8px; background: #fafbfc; font-size: 12.5px; color: #475569; line-height: 1.7; }
.q-opt-key { flex: none; width: 21px; height: 21px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 700; background: #fff; border: 1px solid #cbd5e1; color: #64748b; margin-top: 1px; }
.q-opt-text { flex: 1; min-width: 0; white-space: pre-wrap; word-break: break-word; }
.q-opt-text.missing { color: #b45309; font-style: italic; }
.q-opt.correct { background: #f0fdf4; border-color: #86efac; color: #166534; }
.q-opt.correct .q-opt-key { background: #16a34a; border-color: #16a34a; color: #fff; }
.q-opt.correct .q-opt-text.missing { color: #166534; }
.q-ans-flag { flex: none; font-size: 10px; font-weight: 600; color: #fff; background: #16a34a; border-radius: 999px; padding: 1px 7px; margin-top: 2px; white-space: nowrap; }
.q-options-missing { padding: 8px 10px; font-size: 12px; color: #b45309; background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; line-height: 1.65; }
.q-answer-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 10px; padding-top: 8px; border-top: 1px dashed #eef2f6; }
.q-answer { font-size: 12.5px; color: #64748b; }
.q-answer b { color: #047857; font-size: 14px; letter-spacing: 0.02em; }
.q-review-note { font-size: 11px; color: #b45309; }
.q-toggle { border: 1px solid #dbeafe; background: #eff6ff; color: #1d4ed8; border-radius: 7px; padding: 3px 10px; font-size: 12px; cursor: pointer; font-family: inherit; }
.q-toggle:hover { background: #dbeafe; }
.q-explanation { margin-top: 9px; padding: 10px 12px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 9px; }
.q-exp-title { font-size: 11.5px; font-weight: 700; color: #1d4ed8; margin-bottom: 4px; }
.q-exp-text { font-size: 12.5px; color: #475569; line-height: 1.85; white-space: pre-wrap; word-break: break-word; }
.pager { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 7px; padding-top: 12px; }
.pager-info { font-size: 12px; color: #64748b; margin: 0 6px; }
.pager-info b { color: #1d4ed8; }

/* Toast / modal */
.toast-wrap { position: absolute; bottom: 20px; left: 50%; transform: translateX(-50%); z-index: 60; pointer-events: none; }
.toast { padding: 9px 18px; border-radius: 10px; font-size: 13px; box-shadow: 0 6px 20px rgba(15, 23, 42, 0.18); max-width: 80vw; text-align: center; }
.toast.ok { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.toast.err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.toast-enter-active, .toast-leave-active { transition: opacity 0.2s, transform 0.2s; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translateY(6px); }
.qb-overlay { position: absolute; inset: 0; z-index: 70; background: rgba(15, 23, 42, 0.38); display: flex; align-items: center; justify-content: center; padding: 18px; }
.qb-modal { width: 420px; max-width: 100%; background: #fff; border-radius: 16px; padding: 20px 22px; box-shadow: 0 22px 56px rgba(15, 23, 42, 0.28); }
.qb-modal h3 { margin: 0 0 10px; font-size: 17px; color: #0f172a; }
.qb-modal p { margin: 0; font-size: 12.5px; color: #64748b; line-height: 1.8; }
.qb-modal p b { color: #1e293b; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }

@media (max-width: 1180px) {
  .stat-grid { grid-template-columns: repeat(3, 1fr); }
  .top-grid { grid-template-columns: 1fr; }
  .sources-card { max-height: none; }
}
@media (max-width: 720px) {
  .qb-scroll { padding: 14px 12px 30px; }
  .stat-grid { grid-template-columns: repeat(2, 1fr); }
  .file-grid { grid-template-columns: 1fr; }
  .browser-card, .upload-card { padding: 14px 13px; }
  .q-card { padding: 11px 12px 10px; }
}
</style>
