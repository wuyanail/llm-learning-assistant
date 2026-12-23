<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  getQuestionBankStats, listQuestionBank, importQuestionBankAsync, deleteQuestionBankSource,
  createQuestionBankQuestion, updateQuestionBankQuestion, uploadQuestionBankImage, deleteQuestionBankImage,
  getQuestionBankQuestion, submitQuestionBankQuestion, getMyQuestionBankSubmissions,
  setQuestionBankReview, clearQuestionBankReviews,
} from '../api'
import { jobState, refreshJobs, addLocalJob, isJobActive } from '../jobs'

const props = defineProps({ user: { type: Object, default: null } })
const isAdmin = computed(() => props.user?.role === 'admin')
const LETTERS = ['A', 'B', 'C', 'D']
const PART_OPTIONS = [
  { code: 'ds', name: '数据结构' },
  { code: 'co', name: '计算机组成原理' },
  { code: 'os', name: '操作系统' },
  { code: 'cn', name: '计算机网络' },
]
const IMAGE_TARGET_TABS = [
  { key: 'stem', label: '题干' },
  { key: 'option:A', label: '选项 A' },
  { key: 'option:B', label: '选项 B' },
  { key: 'option:C', label: '选项 C' },
  { key: 'option:D', label: '选项 D' },
  { key: 'explanation', label: '解析' },
]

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
const importJobs = computed(() => jobState.jobs.filter((j) => j.kind === 'question_import').slice(0, 5))
const lastMessage = ref('')
const lastReport = ref(null)
const lastDuplicate = ref(false)
const lastSourceId = ref('')

// 浏览
const filters = reactive({ part: '', chapter: '', search: '' })
const onlyReview = ref(false)
const page = ref(1)
const pageSize = ref(20) // 每页显示数量，可自定义（10/20/50/100）
const pageInput = ref('1') // 底部跳转输入框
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

// 手动新增/编辑题目
const editModal = ref(null) // { mode:'create'|'edit', id, part_code, chapter_key, chapter_title, stem, options[4], answer, explanation }
const editSaving = ref(false)
const editError = ref('')

// 图片附件管理（题干 / 选项 A-D / 解析，均可多张）
const imageModal = ref(null) // { question }
const imageTarget = ref('stem')
const uploadingImages = ref(false)
const imageError = ref('')
const imageInput = ref(null)
const previewImage = ref(null)

// 普通用户：答案折叠展开（点击时再读取详情接口）
const answerLoading = reactive({})
// 管理员：清除需人工核对标记
const reviewBusy = reactive({})
const clearingReviews = ref(false)

// 普通用户：题目提交申请
const submitModal = ref(null) // { part_code, chapter_key, chapter_title, stem, options[4], answer, explanation }
const submitSaving = ref(false)
const submitError = ref('')
const mySubsModal = ref(false)
const mySubs = ref([])
const mySubsLoading = ref(false)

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
    const params = { page: page.value, page_size: pageSize.value }
    if (filters.part) params.part_code = filters.part
    if (filters.chapter) params.chapter = filters.chapter
    if (filters.search.trim()) params.search = filters.search.trim()
    if (onlyReview.value) params.needs_review = true
    const r = await listQuestionBank(params)
    if (seq !== loadSeq) return
    questions.value = r.data.items || []
    total.value = r.data.total || 0
    totalPages.value = r.data.total_pages || 1
    pageInput.value = String(page.value)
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
    const r = await importQuestionBankAsync(fd)
    const job = r.data.job || {}
    if (job.id) addLocalJob(job)
    qFile.value = null
    sFile.value = null
    titleInput.value = ''
    if (qInput.value) qInput.value.value = ''
    if (sInput.value) sInput.value.value = ''
    await refreshJobs()
    showToast('已提交后台题目解析任务，可继续浏览题库、切换页面或选择下一批 PDF')
  } catch (e) {
    importError.value = '提交后台导入失败：' + errMsg(e)
  } finally {
    importing.value = false
  }
}

function applyImportResult(data) {
  const src = data.source || {}
  const rep = data.report || {}
  lastDuplicate.value = !!data.duplicate
  lastMessage.value = data.message || ''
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
  stats.value = data.stats || stats.value
}

async function refreshBankAfterImport() {
  try {
    const sr = await getQuestionBankStats()
    stats.value = sr.data.stats || stats.value
    sources.value = sr.data.sources || []
  } catch (e) { /* 保持当前统计，任务结果仍可见 */ }
  await loadQuestions()
}

const knownImportJobStatus = new Map()

async function refreshAfterImportJobs(jobs) {
  let needRefresh = false
  for (const job of jobs) {
    if (job.kind !== 'question_import') continue
    const prev = knownImportJobStatus.get(job.id)
    knownImportJobStatus.set(job.id, job.status)
    if (!prev) continue
    if (prev === job.status || isJobActive(job)) continue
    if (job.status === 'succeeded') {
      const res = job.result || {}
      applyImportResult(res)
      needRefresh = true
      showToast(res.duplicate ? '后台导入完成：该试卷已在题库中，无需重复导入' : `后台题目导入完成：「${job.title}」已加入题库`)
    } else if (job.status === 'failed') {
      importError.value = '后台导入失败：' + (job.error || '请重试')
      showToast(`后台题目导入失败：「${job.title}」`, 'err')
    }
  }
  if (needRefresh) await refreshBankAfterImport()
}

watch(() => jobState.jobs, (jobs) => { refreshAfterImportJobs(jobs) }, { deep: true, immediate: true })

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
watch(page, (v) => { pageInput.value = String(v) })

// 页码区间按钮：始终至少显示首页、末页与当前页附近页码，超出部分用省略号
const visiblePages = computed(() => {
  const t = totalPages.value
  const p = page.value
  if (t <= 7) return Array.from({ length: t }, (_, i) => i + 1)
  if (p <= 4) return [1, 2, 3, 4, 5, '...', t]
  if (p >= t - 3) return [1, '...', t - 4, t - 3, t - 2, t - 1, t]
  return [1, '...', p - 1, p, p + 1, '...', t]
})
const rangeStart = computed(() => (total.value === 0 ? 0 : (page.value - 1) * pageSize.value + 1))
const rangeEnd = computed(() => Math.min(total.value, page.value * pageSize.value))

watch(pageSize, (nv, ov) => {
  if (nv === ov) return
  page.value = 1
  loadQuestions()
  nextTick(() => browserRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
})

function goPage(n) {
  const target = Math.min(Math.max(1, Number(n) || 1), totalPages.value)
  pageInput.value = String(target)
  if (target === page.value) return
  page.value = target
  loadQuestions()
  nextTick(() => browserRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}

// 在有效页码范围 [1, totalPages] 内自定义跳转
function goToCustomPage() {
  const raw = String(pageInput.value ?? '').trim()
  const n = Number(raw)
  if (!Number.isInteger(n) || n < 1 || n > totalPages.value) {
    showToast(`请输入 1 ~ ${totalPages.value} 之间的页码`, 'err')
    pageInput.value = String(page.value)
    return
  }
  goPage(n)
}

function toggleExpanded(id) {
  expanded[id] = !expanded[id]
}

// 普通用户点击“查看答案与解析”：再向详情接口读取（列表接口不返回答案）
async function toggleAnswer(q) {
  if (isAdmin.value || !q.answer_hidden) {
    toggleExpanded(q.id)
    return
  }
  if (expanded[q.id]) {
    expanded[q.id] = false
    return
  }
  if (answerLoading[q.id]) return
  answerLoading[q.id] = true
  try {
    const r = await getQuestionBankQuestion(q.id)
    const detail = r.data.question
    const idx = questions.value.findIndex((x) => x.id === q.id)
    if (idx >= 0) questions.value[idx] = { ...questions.value[idx], ...detail, answer_hidden: false }
    expanded[q.id] = true
  } catch (e) {
    showToast('获取答案与解析失败：' + errMsg(e), 'err')
  } finally {
    delete answerLoading[q.id]
  }
}

// 管理员：逐题标为已核对 / 一键清除全部需人工核对
async function markReviewed(q) {
  if (!isAdmin.value || reviewBusy[q.id]) return
  reviewBusy[q.id] = true
  try {
    const r = await setQuestionBankReview(q.id, false)
    updateQuestionInList(r.data.question)
    if (r.data.stats) stats.value = r.data.stats
    if (r.data.sources) sources.value = r.data.sources
    showToast('已标记为已核对，需人工核对标记已清除')
    await loadQuestions()
  } catch (e) {
    showToast('标记已核对失败：' + errMsg(e), 'err')
  } finally {
    delete reviewBusy[q.id]
  }
}

async function clearAllReviews() {
  if (!isAdmin.value || clearingReviews.value || !stats.value.needs_review) return
  clearingReviews.value = true
  try {
    const r = await clearQuestionBankReviews()
    if (r.data.stats) stats.value = r.data.stats
    if (r.data.sources) sources.value = r.data.sources
    showToast(`已清除 ${r.data.cleared_count} 道题的需人工核对标记`)
    await loadQuestions()
  } catch (e) {
    showToast('清除全部核对标记失败：' + errMsg(e), 'err')
  } finally {
    clearingReviews.value = false
  }
}

// 普通用户：申请提交题目 / 查看我的提交
function openSubmitQuestion() {
  submitError.value = ''
  const ch = chapterOptions.value.find((c) => c.chapter_uid === filters.chapter)
  submitModal.value = {
    part_code: filters.part || 'ds',
    chapter_key: ch?.chapter_key || '',
    chapter_title: ch?.chapter_title || '',
    stem: '', options: ['', '', '', ''], answer: 'A', explanation: '',
  }
}

function closeSubmitModal() {
  if (submitSaving.value) return
  submitModal.value = null
  submitError.value = ''
}

async function saveSubmission() {
  const m = submitModal.value
  if (!m || submitSaving.value) return
  submitError.value = ''
  submitSaving.value = true
  try {
    await submitQuestionBankQuestion({
      part_code: m.part_code, chapter_key: m.chapter_key || '1', chapter_title: m.chapter_title || '',
      stem: m.stem, options: m.options, answer: m.answer, explanation: m.explanation,
    })
    submitModal.value = null
    showToast('题目已提交，等待管理员审核')
    await loadMySubmissions()
    mySubsModal.value = true
  } catch (e) {
    submitError.value = '提交失败：' + errMsg(e)
  } finally {
    submitSaving.value = false
  }
}

async function loadMySubmissions() {
  mySubsLoading.value = true
  try {
    mySubs.value = (await getMyQuestionBankSubmissions()).data.submissions || []
  } catch (e) {
    showToast('加载我的提交失败：' + errMsg(e), 'err')
  } finally {
    mySubsLoading.value = false
  }
}

function openMySubmissions() {
  mySubsModal.value = true
  loadMySubmissions()
}

function subStatusLabel(s) {
  return { pending: '待管理员审核', approved: '已通过并入库', rejected: '已驳回' }[s] || s
}

function answerHas(q, letter) {
  const ans = String(q.answer || '').trim()
  if (!ans) return false
  if (/^[A-D](?:、[A-D])*$/.test(ans)) return ans.split('、').includes(letter)
  if (/[①-⑳]/.test(ans)) return new RegExp('[①-⑳]\\s*' + letter).test(ans)
  return ans === letter
}

// ------------------------------------------------------------ 图片附件辅助
function targetImages(q, target) {
  return (q && q.images && q.images[target]) || []
}

function stemImages(q) {
  return targetImages(q, 'stem')
}

function optionImages(q, letter) {
  return targetImages(q, 'option:' + letter)
}

function explanationImages(q) {
  return targetImages(q, 'explanation')
}

function imageCount(q) {
  if (!q || !q.images) return 0
  return Object.values(q.images).reduce((sum, arr) => sum + (arr ? arr.length : 0), 0)
}

function updateQuestionInList(q) {
  if (!q) return
  questions.value = questions.value.map((x) => (x.id === q.id ? q : x))
  if (imageModal.value && imageModal.value.question && imageModal.value.question.id === q.id) {
    imageModal.value = { question: q }
  }
}

// ------------------------------------------------------------ 手动新增 / 编辑题目
function openCreateQuestion() {
  editError.value = ''
  editModal.value = {
    mode: 'create', id: '', part_code: filters.part || 'ds', chapter_key: '',
    chapter_title: '', stem: '', options: ['', '', '', ''], answer: 'A', explanation: '',
  }
}

function openEditQuestion(q) {
  editError.value = ''
  const opts = q.options || []
  editModal.value = {
    mode: 'edit', id: q.id, part_code: q.part_code,
    chapter_key: q.chapter_key || '', chapter_title: q.chapter_title || '',
    stem: q.stem || '', options: [0, 1, 2, 3].map((i) => opts[i] || ''),
    answer: q.answer || 'A', explanation: q.explanation || '',
  }
}

function closeEditModal() {
  if (editSaving.value) return
  editModal.value = null
  editError.value = ''
}

async function saveQuestion() {
  const m = editModal.value
  if (!m || editSaving.value) return
  editSaving.value = true
  editError.value = ''
  try {
    if (m.mode === 'create') {
      const r = await createQuestionBankQuestion({
        part_code: m.part_code,
        chapter_key: m.chapter_key || '1',
        chapter_title: m.chapter_title || '',
        stem: m.stem,
        options: m.options,
        answer: m.answer,
        explanation: m.explanation,
      })
      const q = r.data.question
      editModal.value = null
      showToast('题目已保存，可继续为其上传题干/选项/解析图片')
      await loadStats()
      page.value = 1
      await loadQuestions()
      openImageModal(q)
    } else {
      const r = await updateQuestionBankQuestion(m.id, {
        stem: m.stem, options: m.options, answer: m.answer, explanation: m.explanation,
      })
      const q = r.data.question
      editModal.value = null
      updateQuestionInList(q)
      if (r.data.stats) stats.value = r.data.stats
      if (r.data.sources) sources.value = r.data.sources
      showToast('题目已更新')
    }
  } catch (e) {
    editError.value = '保存失败：' + errMsg(e)
  } finally {
    editSaving.value = false
  }
}

// ------------------------------------------------------------ 图片上传 / 删除 / 预览
function openImageModal(q) {
  imageModal.value = { question: q }
  imageTarget.value = 'stem'
  imageError.value = ''
}

function closeImageModal() {
  if (uploadingImages.value) return
  imageModal.value = null
  imageError.value = ''
}

function triggerImagePick() {
  if (uploadingImages.value || !imageModal.value) return
  imageInput.value?.click()
}

async function onImagesSelected(event) {
  const files = [...(event.target.files || [])]
  event.target.value = ''
  if (!files.length || !imageModal.value) return
  const questionId = imageModal.value.question.id
  uploadingImages.value = true
  imageError.value = ''
  try {
    const r = await uploadQuestionBankImage(questionId, imageTarget.value, files)
    updateQuestionInList(r.data.question)
    if (r.data.stats) stats.value = r.data.stats
    if (r.data.sources) sources.value = r.data.sources
    showToast(`已上传 ${files.length} 张图片到「${IMAGE_TARGET_TABS.find((t) => t.key === imageTarget.value)?.label || imageTarget.value}」`)
  } catch (e) {
    imageError.value = '图片上传失败：' + errMsg(e)
  } finally {
    uploadingImages.value = false
  }
}

async function removeAttachment(img) {
  if (!img || uploadingImages.value) return
  imageError.value = ''
  try {
    const r = await deleteQuestionBankImage(img.id)
    updateQuestionInList(r.data.question)
    if (r.data.stats) stats.value = r.data.stats
    if (r.data.sources) sources.value = r.data.sources
    showToast('已删除图片')
  } catch (e) {
    imageError.value = '删除图片失败：' + errMsg(e)
  }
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
          <p>上传「题目册 PDF + 对应解析册 PDF」，自动按题号一一配对并整理为结构化题目；本地规则优先，AI 只整理极少数异常题。解析在后台进行，提交后即可继续操作或选择下一批。</p>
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
          <div><div class="stat-num">{{ stats.local_count }}</div><div class="stat-label">本地 / 手动整理</div><div class="stat-sub">零 AI 调用完成</div></div>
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

      <div v-if="isAdmin" class="top-grid">
        <!-- 上传 -->
        <section class="upload-card">
          <div class="card-head">
            <div>
              <h3>上传题目与解析</h3>
              <p>请同时选择对应的两份 PDF：题目册（含题干、选项）与解析册（含答案、解析）。提交到后台后可继续浏览、切换页面或选择下一批。</p>
            </div>
            <span class="card-badge">后台解析 · 可连续上传</span>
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
              <span v-if="importing" class="spinner small"></span>{{ importing ? '正在提交后台任务…' : '提交后台识别入库' }}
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
              <div class="ip-title">正在上传并提交题目 PDF / 解析 PDF 到后台…</div>
              <div class="ip-sub">文件提交后任务立即进入后台队列，可继续浏览题库、切换页面或选择下一批 PDF；解析完成后会自动刷新结果。</div>
            </div>
          </div>
          <div v-if="importJobs.length" class="async-job-panel">
            <div class="async-job-panel-head"><strong>后台导入任务</strong><span>解析在后台进行，可继续操作或选择下一批</span></div>
            <div v-for="job in importJobs" :key="job.id" class="async-job-row" :class="job.status">
              <span class="async-job-status">{{ job.status_label }}</span>
              <span class="async-job-title" :title="job.title">{{ job.title }}</span>
              <span class="async-job-msg">{{ job.status === 'failed' ? job.error : job.message }}</span>
              <span v-if="isJobActive(job)" class="async-job-pct">{{ job.progress }}%</span>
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

      <!-- 普通用户：没有上传/编辑题库权限，仅可申请提交题目 -->
      <section v-if="!isAdmin" class="user-submit-banner">
        <div class="usb-icon">✎</div>
        <div class="usb-text">
          <h3>题库由管理员维护，所有用户共享</h3>
          <p>你可以浏览题库、展开查看答案与解析，或用题库组卷。发现好题可以申请提交，管理员审核通过后会进入公共题库。</p>
        </div>
        <div class="usb-actions">
          <button class="btn primary small" @click="openSubmitQuestion">＋ 提交题目</button>
          <button class="btn small" @click="openMySubmissions">我的提交记录</button>
        </div>
      </section>

      <!-- 导入报告 -->
      <section v-if="isAdmin && lastReport" class="report-card" :class="{ duplicate: lastDuplicate }">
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
          <div class="browser-head-right">
            <button v-if="isAdmin" class="btn small primary new-q-btn" @click="openCreateQuestion">＋ 新增题目</button>
            <button v-else class="btn small primary new-q-btn" @click="openSubmitQuestion">＋ 提交题目</button>
            <button
              v-if="isAdmin && stats.needs_review > 0" class="btn small review-clear-btn"
              :disabled="clearingReviews" title="把所有题目标记为已核对，清除需人工核对计数"
              @click="clearAllReviews"
            >{{ clearingReviews ? '清除中…' : `✓ 全部标为已核对（${stats.needs_review}）` }}</button>
            <div class="part-tabs">
              <button class="part-tab" :class="{ active: filters.part === '' }" @click="changePart('')">全部 <b>{{ stats.total_questions }}</b></button>
              <button
                v-for="p in stats.parts" :key="p.part_code" class="part-tab"
                :class="[{ active: filters.part === p.part_code }, 'pt-' + p.part_code]"
                @click="changePart(p.part_code)"
              >{{ p.part_name }} <b>{{ p.count }}</b></button>
            </div>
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
              <span v-else-if="q.origin === 'manual'" class="q-flag manual">手动添加/编辑</span>
              <span v-else class="q-flag local">本地解析</span>
            </div>
            <div class="q-stem">{{ q.stem || '（题干为图片，请查看下方图片）' }}</div>
            <div v-if="stemImages(q).length" class="q-images q-stem-images">
              <div v-for="img in stemImages(q)" :key="img.id" class="q-img-card">
                <img :src="img.url" :alt="img.original_name || '题干图片'" loading="lazy" @click="previewImage = img" />
              </div>
            </div>
            <div v-if="q.options && q.options.length" class="q-options">
              <div v-for="(opt, oi) in q.options" :key="oi" class="q-opt" :class="{ correct: answerHas(q, LETTERS[oi]) }">
                <span class="q-opt-key">{{ LETTERS[oi] }}</span>
                <div class="q-opt-body">
                  <span v-if="opt || !optionImages(q, LETTERS[oi]).length" class="q-opt-text" :class="{ missing: !opt }">{{ opt || '（原题此处可能为图片/公式，PDF 文本层未能提取）' }}</span>
                  <div v-if="optionImages(q, LETTERS[oi]).length" class="q-opt-images">
                    <div v-for="img in optionImages(q, LETTERS[oi])" :key="img.id" class="q-img-card small">
                      <img :src="img.url" :alt="img.original_name || ('选项' + LETTERS[oi] + '图片')" loading="lazy" @click="previewImage = img" />
                    </div>
                  </div>
                </div>
                <span v-if="answerHas(q, LETTERS[oi])" class="q-ans-flag">答案</span>
              </div>
            </div>
            <div v-else class="q-options-missing">
              未能从 PDF 中提取选项内容（可能为图片或特殊版式）。可重新上传并启用「异常题允许 AI 批量整理」，或点击「编辑 / 图片」人工补充。
            </div>
            <div class="q-answer-bar">
              <template v-if="!isAdmin && q.answer_hidden">
                <span class="q-answer hidden-answer">🔒 答案与解析已隐藏</span>
              </template>
              <template v-else>
                <span class="q-answer">答案：<b>{{ q.answer || '未识别' }}</b></span>
                <span v-if="q.needs_review" class="q-review-note">建议对照原 PDF 核对</span>
              </template>
              <span class="q-spacer"></span>
              <template v-if="isAdmin">
                <button v-if="q.needs_review" class="q-act review-ok" :disabled="reviewBusy[q.id]" @click="markReviewed(q)">{{ reviewBusy[q.id] ? '处理中…' : '✓ 标记已核对' }}</button>
                <button class="q-act" @click="openEditQuestion(q)">✎ 编辑</button>
                <button class="q-act img" @click="openImageModal(q)">图片管理{{ imageCount(q) ? '（' + imageCount(q) + '）' : '' }}</button>
              </template>
              <button class="q-toggle" :disabled="answerLoading[q.id]" @click="toggleAnswer(q)">
                {{ answerLoading[q.id] ? '正在获取答案…' : expanded[q.id] ? '收起解析 ▲' : (!isAdmin && q.answer_hidden ? '查看答案与解析 ▼' : '查看解析 ▼') }}
              </button>
            </div>
            <div v-if="expanded[q.id]" class="q-explanation">
              <div class="q-exp-title">解析</div>
              <div class="q-exp-text">{{ q.explanation || '原解析册未提供该题的详细解析，可上传解析图片或在编辑中补充。' }}</div>
              <div v-if="explanationImages(q).length" class="q-images q-exp-images">
                <div v-for="img in explanationImages(q)" :key="img.id" class="q-img-card">
                  <img :src="img.url" :alt="img.original_name || '解析图片'" loading="lazy" @click="previewImage = img" />
                </div>
              </div>
            </div>
          </article>

        </div>
      </section>
    </div>

    <!-- 固定底部页码栏：始终贴在浏览器可视区域底部 -->
    <div v-if="!loading && !loadError" class="pager-bar">
      <div class="pager-summary">
        <span>共 <b>{{ total }}</b> 题</span>
        <span v-if="total > 0">当前显示第 {{ rangeStart }}–{{ rangeEnd }} 题</span>
        <span>第 <b>{{ page }}</b> / {{ totalPages }} 页</span>
      </div>
      <div class="pager-pages" role="navigation" aria-label="题目分页">
        <button class="pg-btn nav" :disabled="page <= 1 || !total" @click="goPage(page - 1)">‹ 上一页</button>
        <template v-for="(p, idx) in visiblePages" :key="typeof p === 'number' ? 'page-' + p : 'dots-' + idx">
          <span v-if="p === '...'" class="pg-ellipsis">…</span>
          <button v-else class="pg-btn num" :class="{ active: p === page }" :disabled="!total" @click="goPage(p)">{{ p }}</button>
        </template>
        <button class="pg-btn nav" :disabled="page >= totalPages || !total" @click="goPage(page + 1)">下一页 ›</button>
      </div>
      <div class="pager-controls">
        <label class="page-size-control">
          每页
          <select v-model.number="pageSize" class="page-size-select" aria-label="每页显示题数">
            <option :value="10">10</option>
            <option :value="20">20</option>
            <option :value="50">50</option>
            <option :value="100">100</option>
          </select>
          题
        </label>
        <span class="page-jump-control">
          <span>跳至</span>
          <input
            v-model="pageInput" class="page-jump-input" type="number" inputmode="numeric"
            min="1" :max="totalPages" :disabled="!total || totalPages <= 1"
            aria-label="自定义跳转页码" @keyup.enter="goToCustomPage"
          />
          <span>/ {{ totalPages }} 页</span>
          <button class="pg-btn go" :disabled="!total || totalPages <= 1" @click="goToCustomPage">跳转</button>
        </span>
      </div>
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

    <!-- 新增 / 编辑题目 -->
    <div v-if="editModal" class="qb-overlay" @click.self="closeEditModal">
      <div class="qb-modal q-edit-modal">
        <h3>{{ editModal.mode === 'create' ? '新增题目' : '编辑题目' }}</h3>
        <p class="edit-modal-sub">
          {{ editModal.mode === 'create' ? '可先填写题干、选项、答案与解析并保存；保存后会继续打开图片管理，可为题干、选项 A-D、解析上传一张或多张图片。' : '可修改题干、选项文字、答案与解析；图片请使用题卡上的「图片管理」添加或删除。' }}
        </p>
        <div v-if="editModal.mode === 'create'" class="edit-grid three">
          <div class="edit-field">
            <label>科目分类</label>
            <select v-model="editModal.part_code" class="qb-select">
              <option v-for="p in PART_OPTIONS" :key="p.code" :value="p.code">{{ p.name }}</option>
            </select>
          </div>
          <div class="edit-field">
            <label>章节编号（如 7 或 3、4）</label>
            <input v-model="editModal.chapter_key" class="qb-input" type="text" maxlength="16" placeholder="如 7" />
          </div>
          <div class="edit-field">
            <label>章节名称</label>
            <input v-model="editModal.chapter_title" class="qb-input" type="text" maxlength="60" placeholder="如 查找" />
          </div>
        </div>
        <div class="edit-field">
          <label>题干 <small>如果题干为图片，可留空，保存后上传题干图片</small></label>
          <textarea v-model="editModal.stem" class="edit-textarea" rows="3" placeholder="请输入题干…"></textarea>
        </div>
        <div class="edit-options">
          <div v-for="(letter, oi) in LETTERS" :key="letter" class="edit-option-row">
            <span class="edit-opt-key">{{ letter }}</span>
            <textarea v-model="editModal.options[oi]" class="edit-textarea option" rows="2" :placeholder="`选项 ${letter} 的文字内容（若为图片选项可留空，保存后上传该选项图片）`"></textarea>
          </div>
        </div>
        <div class="edit-grid two">
          <div class="edit-field">
            <label>正确答案</label>
            <select v-model="editModal.answer" class="qb-select">
              <option v-for="letter in LETTERS" :key="letter" :value="letter">{{ letter }}</option>
            </select>
          </div>
        </div>
        <div class="edit-field">
          <label>解析 <small>可留空，保存后上传解析图片</small></label>
          <textarea v-model="editModal.explanation" class="edit-textarea" rows="4" placeholder="请输入答案与详细解析…"></textarea>
        </div>
        <div v-if="editError" class="edit-error">{{ editError }}</div>
        <div class="modal-actions">
          <button class="btn" :disabled="editSaving" @click="closeEditModal">取消</button>
          <button class="btn primary" :disabled="editSaving" @click="saveQuestion">{{ editSaving ? '正在保存…' : '保存题目' }}</button>
        </div>
      </div>
    </div>

    <!-- 题目图片管理（多图上传） -->
    <div v-if="imageModal" class="qb-overlay" @click.self="closeImageModal">
      <div class="qb-modal q-image-modal">
        <div class="image-modal-head">
          <div>
            <h3>题目图片管理</h3>
            <p class="image-modal-sub">
              {{ imageModal.question.part_name }} · 第 {{ imageModal.question.chapter_key }} 章 {{ imageModal.question.chapter_title }} · #{{ imageModal.question.number }}
            </p>
          </div>
          <button class="modal-x" :disabled="uploadingImages" @click="closeImageModal">✕</button>
        </div>
        <div class="image-target-tabs">
          <button
            v-for="t in IMAGE_TARGET_TABS" :key="t.key" type="button" class="img-target-tab"
            :class="{ active: imageTarget === t.key }" @click="imageTarget = t.key"
          >
            {{ t.label }}
            <span v-if="targetImages(imageModal.question, t.key).length" class="cnt">{{ targetImages(imageModal.question, t.key).length }}</span>
          </button>
        </div>
        <div class="image-upload-box">
          <div class="image-upload-hint">
            当前为「{{ IMAGE_TARGET_TABS.find(t => t.key === imageTarget)?.label }}」上传图片：支持 PNG / JPG / WEBP / GIF / BMP，单张不超过 8MB，可一次选择多张；每个位置最多 10 张。
          </div>
          <input ref="imageInput" class="file-input" type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" multiple @change="onImagesSelected" />
          <button class="btn primary" :disabled="uploadingImages" @click="triggerImagePick">
            <span v-if="uploadingImages" class="spinner small"></span>{{ uploadingImages ? '正在上传…' : '＋ 选择图片上传（可多选）' }}
          </button>
        </div>
        <div v-if="imageError" class="edit-error">{{ imageError }}</div>
        <div v-if="targetImages(imageModal.question, imageTarget).length" class="image-manage-grid">
          <div v-for="img in targetImages(imageModal.question, imageTarget)" :key="img.id" class="image-manage-item">
            <img :src="img.url" :alt="img.original_name || '题目图片'" @click="previewImage = img" />
            <div class="image-manage-meta">
              <span class="image-name" :title="img.original_name">{{ img.original_name || '图片' }}</span>
              <button class="image-del" :disabled="uploadingImages" title="删除这张图片" @click="removeAttachment(img)">删除</button>
            </div>
          </div>
        </div>
        <div v-else class="image-empty">
          当前「{{ IMAGE_TARGET_TABS.find(t => t.key === imageTarget)?.label }}」还没有图片。可点击上方按钮上传图片（例如把原 PDF 中的题干图、选项图或解析图拍照/截图补充进来）。
        </div>
        <div class="image-modal-tip">
          已为这道题上传 {{ imageCount(imageModal.question) }} 张图片。保存在题库中的数据包含图片引用，模拟考试抽到本题时会自动展示；带图片的题目在答题页与成绩解析页均可查看、放大。
        </div>
        <div class="modal-actions">
          <button class="btn" :disabled="uploadingImages" @click="closeImageModal">完成</button>
        </div>
      </div>
    </div>

    <!-- 普通用户：申请提交题目 -->
    <div v-if="submitModal" class="qb-overlay" @click.self="closeSubmitModal">
      <div class="qb-modal q-edit-modal">
        <h3>申请提交题目</h3>
        <p class="edit-modal-sub">提交后进入管理员审核队列；审核通过后题目会进入公共题库，所有用户都可以查看（答案默认隐藏在「查看答案与解析」中）。普通用户不能直接新增/修改题库题目。</p>
        <div class="edit-grid three">
          <div class="edit-field">
            <label>科目分类</label>
            <select v-model="submitModal.part_code" class="qb-select">
              <option v-for="p in PART_OPTIONS" :key="p.code" :value="p.code">{{ p.name }}</option>
            </select>
          </div>
          <div class="edit-field">
            <label>章节编号（如 7）</label>
            <input v-model="submitModal.chapter_key" class="qb-input" type="text" maxlength="16" placeholder="如 7" />
          </div>
          <div class="edit-field">
            <label>章节名称</label>
            <input v-model="submitModal.chapter_title" class="qb-input" type="text" maxlength="60" placeholder="如 查找" />
          </div>
        </div>
        <div class="edit-field">
          <label>题干</label>
          <textarea v-model="submitModal.stem" class="edit-textarea" rows="3" placeholder="请输入完整题干…"></textarea>
        </div>
        <div class="edit-options">
          <div v-for="(letter, oi) in LETTERS" :key="letter" class="edit-option-row">
            <span class="edit-opt-key">{{ letter }}</span>
            <textarea v-model="submitModal.options[oi]" class="edit-textarea option" rows="2" :placeholder="`选项 ${letter} 内容`"></textarea>
          </div>
        </div>
        <div class="edit-grid two">
          <div class="edit-field">
            <label>正确答案</label>
            <select v-model="submitModal.answer" class="qb-select">
              <option v-for="letter in LETTERS" :key="letter" :value="letter">{{ letter }}</option>
            </select>
          </div>
        </div>
        <div class="edit-field">
          <label>答案解析 <small>便于管理员审核，通过后所有用户可展开查看</small></label>
          <textarea v-model="submitModal.explanation" class="edit-textarea" rows="4" placeholder="请输入详细解析…"></textarea>
        </div>
        <div v-if="submitError" class="edit-error">{{ submitError }}</div>
        <div class="modal-actions">
          <button class="btn" :disabled="submitSaving" @click="closeSubmitModal">取消</button>
          <button class="btn primary" :disabled="submitSaving" @click="saveSubmission">{{ submitSaving ? '正在提交…' : '提交给管理员审核' }}</button>
        </div>
      </div>
    </div>

    <!-- 普通用户：我的提交记录 -->
    <div v-if="mySubsModal" class="qb-overlay" @click.self="mySubsModal = false">
      <div class="qb-modal q-mysubs-modal">
        <div class="image-modal-head">
          <div>
            <h3>我的题目提交</h3>
            <p class="image-modal-sub">管理员审核通过后题目会进入公共题库；被驳回可按备注修改后重新提交。</p>
          </div>
          <button class="modal-x" @click="mySubsModal = false">✕</button>
        </div>
        <div v-if="mySubsLoading" class="image-empty">正在加载提交记录…</div>
        <div v-else-if="!mySubs.length" class="image-empty">还没有提交过题目。可以从题库页点击「＋ 提交题目」申请。</div>
        <div v-else class="mysub-list">
          <article v-for="s in mySubs" :key="s.id" class="mysub-card">
            <div class="mysub-head">
              <span class="mysub-status" :class="'st-' + s.status">{{ subStatusLabel(s.status) }}</span>
              <strong>{{ s.part_name }} · 第 {{ s.chapter_key }} 章 {{ s.chapter_title || '未填写章节名' }}</strong>
              <span class="mysub-time">{{ s.submitted_at }}</span>
            </div>
            <div class="mysub-stem">{{ s.stem }}</div>
            <div class="mysub-options">
              <span v-for="(o, oi) in s.options" :key="oi" :class="{ correct: LETTERS[oi] === s.answer }">{{ LETTERS[oi] }}. {{ o }}</span>
            </div>
            <div class="mysub-ans">正确答案：<b>{{ s.answer }}</b> · 解析：{{ s.explanation }}</div>
            <div v-if="s.review_note" class="mysub-note">审核备注：{{ s.review_note }}（{{ s.reviewed_by }} · {{ s.reviewed_at }}）</div>
            <div v-else-if="s.status === 'pending'" class="mysub-note pending">等待管理员审核中…</div>
          </article>
        </div>
        <div class="modal-actions">
          <button class="btn" @click="mySubsModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 图片预览 -->
    <div v-if="previewImage" class="preview-overlay" @click="previewImage = null">
      <div class="preview-inner" @click.stop>
        <img :src="previewImage.url" :alt="previewImage.original_name || '图片预览'" />
        <div class="preview-bar">
          <span>{{ previewImage.original_name || '图片预览' }}</span>
          <button class="btn small" @click="previewImage = null">关闭</button>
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
.q-flag.manual { color: #1d4ed8; background: #eff6ff; }
.q-flag.warn { color: #b45309; background: #fffbeb; border: 1px solid #fde68a; }
.browser-head-right { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; flex-wrap: wrap; }
.q-stem { font-size: 13.5px; font-weight: 600; color: #1e293b; line-height: 1.78; white-space: pre-wrap; word-break: break-word; margin-bottom: 9px; }
.q-images { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 9px; }
.q-img-card { position: relative; display: inline-flex; border: 1px solid #dbe4ee; border-radius: 10px; overflow: hidden; background: #fff; cursor: zoom-in; }
.q-img-card img { display: block; max-width: 260px; max-height: 190px; object-fit: contain; background: #fff; }
.q-img-card.small img { max-width: 190px; max-height: 140px; }
.q-options { display: flex; flex-direction: column; gap: 5px; }
.q-opt { display: flex; align-items: flex-start; gap: 8px; padding: 6px 9px; border: 1px solid #e8edf4; border-radius: 8px; background: #fafbfc; font-size: 12.5px; color: #475569; line-height: 1.7; }
.q-opt-key { flex: none; width: 21px; height: 21px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 700; background: #fff; border: 1px solid #cbd5e1; color: #64748b; margin-top: 1px; }
.q-opt-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
.q-opt-text { display: block; min-width: 0; white-space: pre-wrap; word-break: break-word; }
.q-opt-text.missing { color: #b45309; font-style: italic; }
.q-opt-images { display: flex; flex-wrap: wrap; gap: 6px; }
.q-opt.correct { background: #f0fdf4; border-color: #86efac; color: #166534; }
.q-opt.correct .q-opt-key { background: #16a34a; border-color: #16a34a; color: #fff; }
.q-opt.correct .q-opt-text.missing { color: #166534; }
.q-ans-flag { flex: none; font-size: 10px; font-weight: 600; color: #fff; background: #16a34a; border-radius: 999px; padding: 1px 7px; margin-top: 2px; white-space: nowrap; }
.q-options-missing { padding: 8px 10px; font-size: 12px; color: #b45309; background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; line-height: 1.65; }
.q-answer-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 10px; padding-top: 8px; border-top: 1px dashed #eef2f6; }
.q-answer { font-size: 12.5px; color: #64748b; }
.q-answer.hidden-answer { color: #b45309; background: #fffbeb; border: 1px solid #fde68a; border-radius: 7px; padding: 2px 8px; font-weight: 600; }
.q-toggle:disabled { opacity: 0.55; cursor: wait; }
.q-answer b { color: #047857; font-size: 14px; letter-spacing: 0.02em; }
.q-review-note { font-size: 11px; color: #b45309; }
.q-toggle { border: 1px solid #dbeafe; background: #eff6ff; color: #1d4ed8; border-radius: 7px; padding: 3px 10px; font-size: 12px; cursor: pointer; font-family: inherit; }
.q-toggle:hover { background: #dbeafe; }
.q-act { border: 1px solid #e2e8f0; background: #fff; color: #475569; border-radius: 7px; padding: 3px 10px; font-size: 12px; cursor: pointer; font-family: inherit; white-space: nowrap; }
.q-act:hover { border-color: #93c5fd; color: #1d4ed8; background: #f8fbff; }
.q-act.img { color: #0f766e; border-color: #99f6e4; background: #f0fdfa; }
.q-act.img:hover { background: #ccfbf1; color: #0f766e; }
.q-act.review-ok { color: #047857; border-color: #6ee7b7; background: #ecfdf5; font-weight: 600; }
.q-act.review-ok:hover { background: #d1fae5; color: #065f46; }
.q-act:disabled { opacity: 0.5; cursor: wait; }
.review-clear-btn { background: #ecfdf5; border-color: #6ee7b7; color: #047857; font-weight: 600; }
.review-clear-btn:hover:not(:disabled) { background: #d1fae5; border-color: #34d399; }
.q-explanation { margin-top: 9px; padding: 10px 12px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 9px; }
.q-exp-title { font-size: 11.5px; font-weight: 700; color: #1d4ed8; margin-bottom: 4px; }
.q-exp-text { font-size: 12.5px; color: #475569; line-height: 1.85; white-space: pre-wrap; word-break: break-word; }
.q-exp-images { margin-top: 9px; margin-bottom: 0; }

/* 固定底部页码栏 */
.pager-bar {
  flex: none;
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px 16px;
  padding: 9px 22px; min-height: 54px; box-sizing: border-box;
  background: #fff; border-top: 1px solid #e2e8f0;
  box-shadow: 0 -6px 18px rgba(15, 23, 42, 0.07);
  z-index: 25;
}
.pager-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 3px 12px; font-size: 12px; color: #64748b; white-space: nowrap; }
.pager-summary b { color: #1d4ed8; }
.pager-pages { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 5px; flex: 1; min-width: 260px; }
.pg-btn {
  height: 30px; min-width: 30px; padding: 0 8px; border: 1px solid #dbe0e7; border-radius: 8px;
  background: #fff; color: #475569; font-size: 12px; font-family: inherit; cursor: pointer; white-space: nowrap;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.pg-btn:hover:not(:disabled) { border-color: #93c5fd; color: #1d4ed8; background: #eff6ff; }
.pg-btn:disabled { opacity: 0.42; cursor: not-allowed; }
.pg-btn.num { padding: 0 6px; font-weight: 600; }
.pg-btn.num.active { background: #2563eb; border-color: #2563eb; color: #fff; box-shadow: 0 2px 6px rgba(37, 99, 235, 0.28); }
.pg-btn.nav { padding: 0 10px; }
.pg-btn.go { color: #1d4ed8; border-color: #bfdbfe; background: #eff6ff; font-weight: 600; }
.pg-ellipsis { color: #94a3b8; font-size: 12px; padding: 0 2px; user-select: none; }
.pager-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 7px 12px; font-size: 12px; color: #64748b; }
.page-size-control { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.page-size-select { height: 29px; border: 1px solid #dbe0e7; border-radius: 7px; background: #fafbfc; font: inherit; font-size: 12px; color: #334155; padding: 0 4px; outline: none; }
.page-size-select:focus { border-color: #60a5fa; background: #fff; }
.page-jump-control { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.page-jump-input { width: 52px; height: 29px; box-sizing: border-box; border: 1px solid #dbe0e7; border-radius: 7px; background: #fafbfc; font: inherit; font-size: 12px; color: #1e293b; text-align: center; padding: 0 4px; outline: none; }
.page-jump-input:focus { border-color: #60a5fa; background: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.page-jump-input:disabled { opacity: 0.5; }

/* Toast / modal */
.toast-wrap { position: absolute; bottom: 76px; left: 50%; transform: translateX(-50%); z-index: 60; pointer-events: none; }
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

/* 普通用户提交题目入口 */
.user-submit-banner {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin-bottom: 16px; padding: 16px 18px;
  background: linear-gradient(120deg, #eff6ff, #f0fdfa); border: 1px solid #bfdbfe; border-radius: 15px;
}
.usb-icon { flex: none; width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center; background: #2563eb; color: #fff; font-size: 19px; box-shadow: 0 6px 14px rgba(37, 99, 235, 0.25); }
.usb-text { flex: 1; min-width: 240px; }
.usb-text h3 { margin: 0 0 4px; font-size: 14.5px; color: #1e3a8a; }
.usb-text p { margin: 0; font-size: 12px; color: #475569; line-height: 1.7; }
.usb-actions { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.usb-actions .btn.small { height: 32px; padding: 0 12px; font-size: 12px; border-radius: 8px; }

/* 我的提交记录 */
.q-mysubs-modal { width: 720px; max-height: 90%; overflow-y: auto; }
.mysub-list { display: flex; flex-direction: column; gap: 10px; margin-top: 12px; }
.mysub-card { border: 1px solid #e6eaf1; border-radius: 11px; padding: 11px 12px; background: #fbfcfe; }
.mysub-head { display: flex; align-items: center; flex-wrap: wrap; gap: 7px; margin-bottom: 6px; font-size: 12.5px; color: #1e293b; }
.mysub-time { margin-left: auto; font-size: 11px; color: #94a3b8; }
.mysub-status { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; }
.mysub-status.st-pending { background: #fffbeb; color: #b45309; border: 1px solid #fde68a; }
.mysub-status.st-approved { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.mysub-status.st-rejected { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.mysub-stem { font-size: 12.5px; font-weight: 600; color: #1e293b; line-height: 1.7; white-space: pre-wrap; }
.mysub-options { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 5px 0; font-size: 12px; color: #64748b; }
.mysub-options span.correct { color: #15803d; font-weight: 600; }
.mysub-ans { font-size: 12px; color: #64748b; line-height: 1.7; white-space: pre-wrap; }
.mysub-ans b { color: #047857; }
.mysub-note { margin-top: 6px; padding: 6px 8px; border-radius: 7px; background: #fffbeb; color: #92400e; font-size: 11.5px; line-height: 1.6; }
.mysub-note.pending { background: #f1f5f9; color: #64748b; }

/* 新增/编辑题目弹窗 */
.q-edit-modal { width: 700px; max-height: 92%; overflow-y: auto; }
.edit-modal-sub { font-size: 12px; color: #64748b; line-height: 1.7; margin-bottom: 12px; }
.edit-grid { display: grid; gap: 10px; margin-bottom: 10px; }
.edit-grid.three { grid-template-columns: 1fr 1fr 1.4fr; }
.edit-grid.two { grid-template-columns: 1fr 1fr; }
.edit-field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; min-width: 0; }
.edit-grid .edit-field { margin-bottom: 0; }
.edit-field > label { font-size: 12px; font-weight: 600; color: #475569; }
.edit-field > label small { font-weight: 400; color: #94a3b8; margin-left: 4px; }
.edit-textarea {
  width: 100%; box-sizing: border-box; resize: vertical; padding: 8px 10px;
  border: 1px solid #dbe0e7; border-radius: 9px; background: #fafbfc;
  font: inherit; font-size: 12.5px; line-height: 1.7; color: #1f2329; outline: none;
}
.edit-textarea:focus { border-color: #60a5fa; background: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.edit-options { display: flex; flex-direction: column; gap: 7px; margin-bottom: 10px; }
.edit-option-row { display: flex; align-items: flex-start; gap: 8px; }
.edit-opt-key { flex: none; width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; background: #eff6ff; color: #1d4ed8; font-size: 12px; font-weight: 700; margin-top: 6px; }
.edit-textarea.option { min-height: 46px; }
.edit-error { margin-top: 8px; padding: 8px 10px; font-size: 12px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 8px; line-height: 1.6; }

/* 图片管理弹窗 */
.q-image-modal { width: 780px; max-height: 92%; overflow-y: auto; }
.modal-x { flex: none; border: 0; background: #f1f5f9; color: #64748b; width: 28px; height: 28px; border-radius: 8px; cursor: pointer; font-size: 13px; }
.modal-x:hover { background: #e2e8f0; color: #334155; }
.image-modal-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.image-modal-head h3 { margin-bottom: 3px; }
.image-modal-sub { margin: 0; font-size: 12px; color: #64748b; }
.image-target-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0 10px; }
.img-target-tab { height: 31px; padding: 0 11px; border: 1px solid #dbe0e7; border-radius: 999px; background: #fff; color: #475569; font-size: 12px; cursor: pointer; font-family: inherit; display: inline-flex; align-items: center; gap: 5px; }
.img-target-tab:hover { border-color: #5eead4; color: #0f766e; }
.img-target-tab.active { background: #0d9488; border-color: #0d9488; color: #fff; font-weight: 600; }
.img-target-tab .cnt { font-size: 10.5px; background: rgba(15, 23, 42, 0.08); border-radius: 999px; padding: 0 6px; line-height: 1.5; }
.img-target-tab.active .cnt { background: rgba(255, 255, 255, 0.24); }
.image-upload-box { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; justify-content: space-between; padding: 10px 12px; background: #f0fdfa; border: 1px solid #99f6e4; border-radius: 11px; }
.image-upload-hint { flex: 1; min-width: 240px; font-size: 11.5px; color: #0f766e; line-height: 1.65; }
.image-manage-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; margin-top: 12px; }
.image-manage-item { border: 1px solid #e6eaf1; border-radius: 11px; overflow: hidden; background: #fafbfc; }
.image-manage-item > img { display: block; width: 100%; height: 140px; object-fit: contain; background: #fff; cursor: zoom-in; border-bottom: 1px solid #eef2f6; }
.image-manage-meta { display: flex; align-items: center; gap: 6px; padding: 6px 7px; }
.image-name { flex: 1; min-width: 0; font-size: 10.5px; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.image-del { flex: none; border: 1px solid #fecaca; background: #fff; color: #b91c1c; border-radius: 6px; font-size: 11px; padding: 2px 7px; cursor: pointer; font-family: inherit; }
.image-del:hover { background: #fef2f2; }
.image-del:disabled { opacity: 0.5; cursor: not-allowed; }
.image-empty { margin-top: 12px; padding: 22px 14px; text-align: center; font-size: 12.5px; color: #94a3b8; line-height: 1.75; border: 1px dashed #dbe0e7; border-radius: 11px; background: #fbfcfd; }
.image-modal-tip { margin-top: 10px; font-size: 11.5px; color: #64748b; line-height: 1.7; }

/* 图片大图预览 */
.preview-overlay { position: fixed; inset: 0; z-index: 120; background: rgba(15, 23, 42, 0.78); display: flex; align-items: center; justify-content: center; padding: 22px; }
.preview-inner { display: flex; flex-direction: column; align-items: center; gap: 10px; max-width: 94vw; max-height: 94vh; }
.preview-inner img { max-width: 90vw; max-height: 82vh; object-fit: contain; background: #fff; border-radius: 12px; box-shadow: 0 20px 60px rgba(0, 0, 0, 0.4); }
.preview-bar { display: flex; align-items: center; gap: 12px; font-size: 12px; color: #e2e8f0; max-width: 90vw; }
.preview-bar span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.async-job-panel { margin-top: 12px; padding: 9px 11px 10px; border: 1px solid #d8f3ec; border-radius: 10px; background: #f6fffc; }
.async-job-panel-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 5px; font-size: 11px; color: #5d7c76; }
.async-job-panel-head strong { font-size: 11.5px; color: #0f766e; }
.async-job-row { display: flex; align-items: center; gap: 8px; padding: 4px 0; font-size: 11px; min-width: 0; }
.async-job-status { flex: none; padding: 1px 6px; border-radius: 999px; background: #e6f7f2; color: #0f766e; font-size: 10px; font-weight: 600; }
.async-job-row.queued .async-job-status { background: #fef3c7; color: #92400e; }
.async-job-row.failed .async-job-status { background: #fee2e2; color: #b91c1c; }
.async-job-row.succeeded .async-job-status { background: #dcfce7; color: #166534; }
.async-job-title { flex: 0 1 auto; min-width: 0; max-width: 190px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; color: #1f2f2c; }
.async-job-msg { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #7a8d89; }
.async-job-row.failed .async-job-msg { color: #b91c1c; }
.async-job-pct { flex: none; font-variant-numeric: tabular-nums; color: #0f766e; font-size: 10px; }

@media (max-width: 1180px) {
  .stat-grid { grid-template-columns: repeat(3, 1fr); }
  .top-grid { grid-template-columns: 1fr; }
  .sources-card { max-height: none; }
  .pager-bar { padding: 8px 14px; }
  .pager-pages { order: 3; flex-basis: 100%; justify-content: center; }
  .pager-controls { margin-left: auto; }
}
@media (max-width: 720px) {
  .qb-scroll { padding: 14px 12px 30px; }
  .pager-bar { padding: 8px 10px; gap: 7px; }
  .pager-summary { width: 100%; justify-content: center; }
  .pager-controls { margin: 0 auto; }
  .pager-pages { min-width: 0; gap: 4px; }
  .stat-grid { grid-template-columns: repeat(2, 1fr); }
  .file-grid { grid-template-columns: 1fr; }
  .browser-card, .upload-card { padding: 14px 13px; }
  .q-card { padding: 11px 12px 10px; }
  .browser-head-right { align-items: flex-start; }
  .edit-grid.three, .edit-grid.two { grid-template-columns: 1fr; }
  .q-edit-modal, .q-image-modal { padding: 16px 14px; }
}
</style>
