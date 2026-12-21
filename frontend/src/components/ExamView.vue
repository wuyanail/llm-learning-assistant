<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import {
  getExamOptions, listExams, generateExam, getExam, startExam,
  saveExamAnswers, submitExam, deleteExam,
} from '../api'

const ACTIVE_KEY = 'llm_exam_active_id'
const LETTERS = ['A', 'B', 'C', 'D']
const GRADE_LABEL_MAP = { llm: '简单', medium: '中等', hard: '困难' }

// ------------------------------------------------------------ 基础状态
const loadingOptions = ref(true)
const loadError = ref('')
const options = ref(null) // 来自 /api/exams/options
const history = ref([])
const toast = ref({ show: false, text: '', kind: 'ok' })
let toastTimer = null

const setup = reactive({
  scope: 'directory', // manual | directory | global | bank_random | bank_category
  directoryId: '',
  difficulty: 'medium', // easy | medium | hard
  duration: 60, // 30 / 60 / 120 / 180
  bankPart: '', // 题库分类：科目 ds/co/os/cn（bank_category 使用）
  bankChapter: '', // 可选章节 chapter_uid；留空表示整个科目
})
const selectedIds = ref([]) // 手动选中的知识点 ID
const pickerSearch = ref('')
const pickerDirFilter = ref('all')

const generating = ref(false)
const generationError = ref('')

// 页面阶段：setup 组卷设置 | ready 待开始 | active 考试中 | result 成绩与解析
const stage = ref('setup')
const exam = ref(null)
const answers = reactive({}) // questionId -> 选项字母 或 文本
const currentIndex = ref(0)
const remaining = ref(0)
const starting = ref(false)
const submitting = ref(false)
const submitError = ref('')
const confirmSubmit = ref(false)
const deleteTarget = ref(null)
const resultFilter = ref('all')
const previewImage = ref(null) // 题目图片放大预览

let timerId = null
let endTs = 0
let saveTimer = null

// ------------------------------------------------------------ 计算属性
const durations = computed(() => options.value?.durations || [])
const selectedDuration = computed(() => durations.value.find((d) => d.minutes === setup.duration) || null)
const selectedDirectory = computed(() => options.value?.directories?.find((d) => d.id === setup.directoryId) || null)
const selectedTotalScore = computed(() => {
  const d = selectedDuration.value
  if (!d || !options.value) return 0
  return d.choice * options.value.choice_score + d.subjective * options.value.subjective_score
})
const pickerItems = computed(() => {
  const all = options.value?.knowledge_points || []
  const q = pickerSearch.value.trim().toLowerCase()
  return all.filter((kp) => {
    if (pickerDirFilter.value !== 'all' && kp.directory_id !== pickerDirFilter.value) return false
    if (!q) return true
    return [kp.name, kp.description || '', kp.directory_name, kp.category].some((x) =>
      String(x).toLowerCase().includes(q),
    )
  })
})
// 题目仓库中可用于选择题组卷的题库池（按科目 / 章节）
const bankParts = computed(() => options.value?.bank?.parts || [])
const bankTotal = computed(() => options.value?.bank?.total || 0)
const selectedBankPart = computed(() => bankParts.value.find((p) => p.part_code === setup.bankPart) || null)
const bankChapters = computed(() => selectedBankPart.value?.chapters || [])
const bankAvailableCount = computed(() => {
  if (setup.scope === 'bank_random') return bankTotal.value
  if (setup.scope === 'bank_category') {
    if (!selectedBankPart.value) return 0
    if (setup.bankChapter) {
      const ch = bankChapters.value.find((c) => c.chapter_uid === setup.bankChapter)
      return ch ? ch.count : 0
    }
    return selectedBankPart.value.count || 0
  }
  return 0
})
const requiredChoiceCount = computed(() => selectedDuration.value?.choice || 0)
const isBankScope = computed(() => setup.scope === 'bank_random' || setup.scope === 'bank_category')
const bankInsufficient = computed(() =>
  isBankScope.value && bankAvailableCount.value < requiredChoiceCount.value,
)
const canGenerate = computed(() => {
  if (!options.value || generating.value) return false
  if (setup.scope === 'manual') return selectedIds.value.length > 0
  if (setup.scope === 'directory') {
    const d = options.value.directories.find((x) => x.id === setup.directoryId)
    return !!d && d.node_count > 0
  }
  if (setup.scope === 'bank_random') return bankTotal.value > 0 && !bankInsufficient.value
  if (setup.scope === 'bank_category') {
    return !!selectedBankPart.value && bankAvailableCount.value > 0 && !bankInsufficient.value
  }
  return options.value.total_nodes > 0
})

const questions = computed(() => exam.value?.questions || [])
const currentQuestion = computed(() => questions.value[currentIndex.value] || null)
const answeredCount = computed(() => questions.value.filter((q) => String(answers[q.id] || '').trim() !== '').length)
const answeredChoiceCount = computed(() => questions.value.filter((q) => q.type === 'choice' && String(answers[q.id] || '').trim() !== '').length)
const answeredSubjectiveCount = computed(() => questions.value.filter((q) => q.type === 'subjective' && String(answers[q.id] || '').trim() !== '').length)
const unansweredCount = computed(() => questions.value.length - answeredCount.value)

const resultQuestions = computed(() => exam.value?.result?.questions || [])
const filteredResultQuestions = computed(() => {
  if (resultFilter.value === 'wrong') return resultQuestions.value.filter((q) => isResultWrong(q))
  if (resultFilter.value === 'subjective') return resultQuestions.value.filter((q) => q.type === 'subjective')
  if (resultFilter.value === 'choice') return resultQuestions.value.filter((q) => q.type === 'choice')
  return resultQuestions.value
})
const wrongCount = computed(() => resultQuestions.value.filter((q) => isResultWrong(q)).length)

// ------------------------------------------------------------ 通用工具
function errMsg(e) {
  return e?.response?.data?.detail || e?.message || '请求失败'
}

// 题目图片附件：题干 / 选项 A-D / 解析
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

function showToast(text, kind = 'ok') {
  toast.value = { show: true, text, kind }
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toast.value.show = false
  }, 4000)
}

function diffLabel(key) {
  if (options.value?.difficulties) {
    const d = options.value.difficulties.find((x) => x.key === key)
    if (d) return d.label
  }
  return GRADE_LABEL_MAP[key] || key
}

function durationLabel(minutes) {
  const d = durations.value.find((x) => x.minutes === minutes)
  return d ? d.label : `${minutes} 分钟`
}

function paperModeLabel(mode) {
  if (mode === 'llm') return 'AI 大模型出题'
  if (mode === 'mixed') return 'AI 出题 + 模板补题'
  if (mode === 'bank_ai') return '题库抽题 + AI 主观题'
  if (mode === 'bank_mixed') return '题库抽题 + AI/模板主观题'
  if (mode === 'bank_template') return '题库抽题 + 模板主观题'
  return '离线智能组卷'
}

function gradingModeLabel(mode) {
  const map = {
    llm: 'AI 大模型评阅',
    mixed: 'AI + 离线要点混合评阅',
    template: '离线关键词评阅',
    none: '主观题均未作答',
  }
  return map[mode] || '自动判分'
}

function statusLabel(status) {
  if (status === 'submitted') return '已交卷'
  if (status === 'active') return '进行中'
  return '待开始'
}

function fmtTime(totalSeconds) {
  const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0))
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = sec % 60
  const pad = (n) => String(n).padStart(2, '0')
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}

function fmtTimeSpan(totalSeconds) {
  if (totalSeconds === null || totalSeconds === undefined) return '—'
  const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0))
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = sec % 60
  const parts = []
  if (h) parts.push(`${h} 小时`)
  if (m) parts.push(`${m} 分`)
  if (s || !parts.length) parts.push(`${s} 秒`)
  return parts.join(' ')
}

// ------------------------------------------------------------ 加载配置 / 历史
async function loadOptions() {
  loadingOptions.value = true
  loadError.value = ''
  try {
    const r = await getExamOptions()
    options.value = r.data
    const dirs = r.data.directories || []
    if (!setup.directoryId || !dirs.some((d) => d.id === setup.directoryId)) {
      const usable = dirs.find((d) => d.node_count > 0) || dirs[0]
      setup.directoryId = usable ? usable.id : ''
    }
    if (!r.data.durations?.some((d) => d.minutes === setup.duration) && r.data.durations?.length) {
      setup.duration = r.data.durations[1]?.minutes || r.data.durations[0].minutes
    }
    const bparts = r.data.bank?.parts || []
    if (!setup.bankPart || !bparts.some((p) => p.part_code === setup.bankPart)) {
      setup.bankPart = bparts[0]?.part_code || ''
      setup.bankChapter = ''
    }
    if (setup.bankChapter && !bparts.some((p) => p.part_code === setup.bankPart && (p.chapters || []).some((c) => c.chapter_uid === setup.bankChapter))) {
      setup.bankChapter = ''
    }
  } catch (e) {
    loadError.value = '加载考试配置失败：' + errMsg(e)
  } finally {
    loadingOptions.value = false
  }
}

async function loadHistory() {
  try {
    const r = await listExams()
    history.value = r.data.exams || []
  } catch (e) {
    /* 历史加载失败不影响组卷 */
  }
}

// ------------------------------------------------------------ 手动选知识点
function toggleKp(id) {
  const arr = selectedIds.value
  const i = arr.indexOf(id)
  if (i >= 0) arr.splice(i, 1)
  else arr.push(id)
}

function selectAllFiltered() {
  const set = new Set(selectedIds.value)
  for (const kp of pickerItems.value) set.add(kp.id)
  selectedIds.value = [...set]
}

function clearSelection() {
  selectedIds.value = []
}

// ------------------------------------------------------------ 生成试卷
async function handleGenerate() {
  if (!canGenerate.value || generating.value) return
  generating.value = true
  generationError.value = ''
  const payload = {
    scope: setup.scope,
    difficulty: setup.difficulty,
    duration_minutes: setup.duration,
  }
  if (setup.scope === 'manual') payload.knowledge_point_ids = [...selectedIds.value]
  if (setup.scope === 'directory') payload.directory_id = setup.directoryId
  if (setup.scope === 'bank_category') {
    payload.bank_part_code = setup.bankPart
    if (setup.bankChapter) payload.bank_chapter = setup.bankChapter
  }
  try {
    const r = await generateExam(payload)
    adoptExam(r.data)
    showToast('模拟卷已生成，请阅读须知后点击「开始考试」')
  } catch (e) {
    generationError.value = '生成模拟卷失败：' + errMsg(e)
  } finally {
    generating.value = false
  }
}

// ------------------------------------------------------------ 计时与试卷接管
function stopTimer() {
  if (timerId) {
    clearInterval(timerId)
    timerId = null
  }
}

function startTimer(seconds) {
  stopTimer()
  endTs = Date.now() + Math.max(0, Number(seconds) || 0) * 1000
  remaining.value = Math.max(0, Math.ceil(Number(seconds) || 0))
  timerId = setInterval(() => {
    const rem = Math.max(0, Math.ceil((endTs - Date.now()) / 1000))
    remaining.value = rem
    if (rem <= 0) {
      stopTimer()
      if (stage.value === 'active' && !submitting.value) submitCurrent(true)
    }
  }, 250)
}

function resetAnswers() {
  for (const key of Object.keys(answers)) delete answers[key]
}

function adoptExam(data) {
  stopTimer()
  clearTimeout(saveTimer)
  exam.value = data
  resetAnswers()
  Object.assign(answers, data.answers || {})
  currentIndex.value = 0
  remaining.value = 0
  generationError.value = ''
  submitError.value = ''
  confirmSubmit.value = false
  resultFilter.value = 'all'

  if (data.status === 'submitted') {
    stage.value = 'result'
    localStorage.removeItem(ACTIVE_KEY)
    return
  }
  localStorage.setItem(ACTIVE_KEY, data.id)
  if (data.status === 'ready') {
    stage.value = 'ready'
    return
  }
  if (data.status === 'active') {
    stage.value = 'active'
    const firstUnanswered = (data.questions || []).findIndex((q) => !String(answers[q.id] || '').trim())
    currentIndex.value = firstUnanswered === -1 ? 0 : firstUnanswered
    if (Number(data.remaining_seconds) <= 0) {
      remaining.value = 0
      submitCurrent(true)
    } else {
      startTimer(Number(data.remaining_seconds))
    }
  }
}

async function handleStart() {
  if (!exam.value || starting.value) return
  starting.value = true
  try {
    const r = await startExam(exam.value.id)
    adoptExam(r.data)
    if (stage.value === 'active' && remaining.value > 0) showToast('考试已开始，倒计时启动')
  } catch (e) {
    showToast('开始考试失败：' + errMsg(e), 'err')
  } finally {
    starting.value = false
  }
}

async function discardReadyExam() {
  if (!exam.value) return
  const id = exam.value.id
  stopTimer()
  localStorage.removeItem(ACTIVE_KEY)
  exam.value = null
  resetAnswers()
  stage.value = 'setup'
  try {
    await deleteExam(id)
  } catch (e) {
    /* ignore */
  }
  await loadHistory()
}

// ------------------------------------------------------------ 作答
function isAnswered(qid) {
  return String(answers[qid] || '').trim() !== ''
}

function selectChoice(letter) {
  if (stage.value !== 'active' || submitting.value || !currentQuestion.value) return
  answers[currentQuestion.value.id] = letter
  scheduleSave()
}

function onSubjectiveInput(event) {
  if (!currentQuestion.value) return
  answers[currentQuestion.value.id] = event.target.value
  scheduleSave()
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(autosaveAnswers, 600)
}

async function autosaveAnswers() {
  if (stage.value !== 'active' || !exam.value || submitting.value) return
  try {
    await saveExamAnswers(exam.value.id, { ...answers })
  } catch (e) {
    /* 自动保存失败不打断答题；提交时会携带完整答案 */
  }
}

function goToQuestion(i) {
  const idx = Math.max(0, Math.min(questions.value.length - 1, i))
  currentIndex.value = idx
}

// ------------------------------------------------------------ 提交与自动判分
async function submitCurrent(auto = false) {
  if (submitting.value || !exam.value || stage.value !== 'active') return
  submitting.value = true
  submitError.value = ''
  confirmSubmit.value = false
  clearTimeout(saveTimer)
  const savedRemaining = remaining.value
  stopTimer()
  try {
    const r = await submitExam(exam.value.id, { answers: { ...answers }, auto: !!auto })
    const data = r.data
    exam.value = data
    stage.value = 'result'
    localStorage.removeItem(ACTIVE_KEY)
    resultFilter.value = 'all'
    remaining.value = 0
    showToast(auto ? '考试时间到，已自动交卷并完成判分' : '交卷成功，已完成自动判分')
  } catch (e) {
    submitError.value = '交卷失败：' + errMsg(e)
    showToast(submitError.value, 'err')
    if (savedRemaining > 0) startTimer(savedRemaining)
  } finally {
    submitting.value = false
  }
}

async function resetToSetup() {
  stopTimer()
  clearTimeout(saveTimer)
  exam.value = null
  resetAnswers()
  currentIndex.value = 0
  remaining.value = 0
  resultFilter.value = 'all'
  submitError.value = ''
  confirmSubmit.value = false
  stage.value = 'setup'
  await loadOptions()
  await loadHistory()
}

// ------------------------------------------------------------ 历史试卷
async function openHistoryExam(id) {
  try {
    const r = await getExam(id)
    adoptExam(r.data)
  } catch (e) {
    showToast('打开试卷失败：' + errMsg(e), 'err')
    await loadHistory()
  }
}

function askDeleteHistory(h) {
  deleteTarget.value = h
}

async function doDeleteHistory() {
  const h = deleteTarget.value
  deleteTarget.value = null
  if (!h) return
  try {
    await deleteExam(h.id)
    if (exam.value?.id === h.id) {
      stopTimer()
      localStorage.removeItem(ACTIVE_KEY)
      exam.value = null
      stage.value = 'setup'
    }
    await loadHistory()
    showToast('已删除试卷')
  } catch (e) {
    showToast('删除失败：' + errMsg(e), 'err')
  }
}

// ------------------------------------------------------------ 成绩与解析
function isResultWrong(q) {
  if (q.type === 'choice') return !q.is_correct
  return Number(q.score_awarded) < Number(q.max_score)
}

function resultOptionClass(q, letter) {
  if (letter === q.answer) return 'opt-correct'
  if (letter === q.user_answer) return 'opt-wrong'
  return ''
}

function scoreRingStyle(pct) {
  const p = Math.max(0, Math.min(100, Number(pct) || 0))
  return { background: `conic-gradient(#2563eb ${p}%, #e2e8f0 0)` }
}

// ------------------------------------------------------------ 生命周期
onMounted(async () => {
  await loadOptions()
  await loadHistory()
  const savedId = localStorage.getItem(ACTIVE_KEY)
  if (savedId) {
    try {
      const r = await getExam(savedId)
      adoptExam(r.data)
    } catch (e) {
      localStorage.removeItem(ACTIVE_KEY)
    }
  }
})

onBeforeUnmount(() => {
  stopTimer()
  clearTimeout(saveTimer)
  clearTimeout(toastTimer)
  if (stage.value === 'active' && exam.value) {
    saveExamAnswers(exam.value.id, { ...answers }).catch(() => {})
  }
})
</script>

<template>
  <div class="exam-view">
    <div v-if="loadingOptions" class="exam-center">
      <span class="spinner"></span>
      <span>正在加载考试配置…</span>
    </div>

    <div v-else-if="loadError" class="exam-center">
      <div class="exam-error-box">
        <div>{{ loadError }}</div>
        <button class="btn primary" @click="loadOptions">重新加载</button>
      </div>
    </div>

    <!-- ============================ 组卷设置 ============================ -->
    <div v-else-if="stage === 'setup'" class="exam-scroll">
      <div class="exam-hero">
        <div>
          <h2>模拟考试</h2>
          <p>按知识图谱知识点或题目仓库生成限时模拟卷，交卷后自动判分并给出逐题解析。</p>
        </div>
        <div class="hero-pills">
          <span class="hero-pill">限时考试</span>
          <span class="hero-pill">自动判分</span>
          <span class="hero-pill">逐题解析</span>
          <span class="hero-pill ratio">选择题 : 主观题 = 6 : 4</span>
        </div>
      </div>

      <div class="setup-card">
        <!-- 1. 出题范围 -->
        <section class="cfg-section">
          <div class="cfg-title"><span class="step">1</span> 出题范围 <small>选择知识图谱范围，或从题目仓库随机 / 按分类抽题</small></div>
          <div class="scope-grid">
            <button type="button" class="scope-card" :class="{ active: setup.scope === 'manual' }" @click="setup.scope = 'manual'">
              <span class="scope-ico sm">选</span>
              <div>
                <strong>用户选择知识点</strong>
                <span>自己勾选知识点，AI 围绕所选知识点出题</span>
              </div>
            </button>
            <button type="button" class="scope-card" :class="{ active: setup.scope === 'directory' }" @click="setup.scope = 'directory'">
              <span class="scope-ico dir">AI</span>
              <div>
                <strong>AI · 当前目录统一出题</strong>
                <span>按所选分类目录（课程）内的全部知识点统一命题</span>
              </div>
            </button>
            <button type="button" class="scope-card" :class="{ active: setup.scope === 'global' }" @click="setup.scope = 'global'">
              <span class="scope-ico glb">AI</span>
              <div>
                <strong>AI · 全局知识点统一出题</strong>
                <span>汇总所有分类目录的知识点，统一生成一套试卷</span>
              </div>
            </button>
            <button type="button" class="scope-card bank-card" :class="{ active: setup.scope === 'bank_random' }" @click="setup.scope = 'bank_random'">
              <span class="scope-ico bkr">库</span>
              <div>
                <strong>题库 · 随机抽题</strong>
                <span>从题目仓库全部可用选择题中随机抽取，适合综合自测</span>
              </div>
            </button>
            <button type="button" class="scope-card bank-card" :class="{ active: setup.scope === 'bank_category' }" @click="setup.scope = 'bank_category'">
              <span class="scope-ico bkc">类</span>
              <div>
                <strong>题库 · 按分类抽题</strong>
                <span>按题目仓库的科目/章节分类抽取，适合分章节专项练习</span>
              </div>
            </button>
          </div>

          <div v-if="setup.scope === 'directory'" class="scope-detail">
            <label class="cfg-label" for="exam-dir-select">选择课程目录</label>
            <select id="exam-dir-select" v-model="setup.directoryId" class="cfg-select">
              <option v-for="d in options.directories" :key="d.id" :value="d.id" :disabled="d.node_count === 0">
                {{ d.name }}（{{ d.node_count }} 个知识点）
              </option>
            </select>
            <div v-if="selectedDirectory" class="scope-tip" :class="{ warn: selectedDirectory.node_count === 0 }">
              <template v-if="selectedDirectory.node_count > 0">将从「{{ selectedDirectory.name }}」目录的 {{ selectedDirectory.node_count }} 个知识点中统一出题。</template>
              <template v-else>该目录暂无知识点，请先在「知识图谱」页添加或抽取。</template>
            </div>
            <div v-if="!options.directories.some(d => d.node_count > 0)" class="scope-tip warn">
              当前知识图谱还没有任何知识点，请先到「知识图谱」页上传资料并抽取知识点。
            </div>
          </div>

          <div v-else-if="setup.scope === 'global'" class="scope-detail">
            <div class="scope-tip" :class="{ warn: options.total_nodes === 0 }">
              将从全局 <b>{{ options.total_nodes }}</b> 个知识点（{{ options.directories.length }} 个目录）中统一出题。
              <template v-if="options.total_nodes === 0">当前知识图谱为空，请先到「知识图谱」页生成知识点。</template>
            </div>
          </div>

          <div v-else-if="setup.scope === 'bank_random'" class="scope-detail bank-detail">
            <div class="bank-stat-line">
              <span class="bank-pill total">题目仓库可用选择题 <b>{{ bankTotal }}</b> 道</span>
              <span class="bank-pill pick">本卷随机抽取 <b>{{ requiredChoiceCount }}</b> 道</span>
              <span class="bank-pill ai">主观题 {{ selectedDuration?.subjective || 0 }} 道由 AI 按相同范围与难度生成</span>
            </div>
            <div class="scope-tip" :class="{ warn: bankInsufficient || bankTotal === 0 }">
              <template v-if="bankTotal === 0">
                题目仓库暂无可用于组卷的选择题，请先到「题库」页上传题目册 PDF 与对应解析册 PDF。
              </template>
              <template v-else-if="bankInsufficient">
                题库当前只有 {{ bankTotal }} 道可用选择题，不足本卷所需 {{ requiredChoiceCount }} 道，请缩短考试时长或先导入更多题库。
              </template>
              <template v-else>
                每次生成都会从全部 {{ bankTotal }} 道可用选择题中<b>随机抽取 {{ requiredChoiceCount }} 道</b>作为选择题，不重复；题量配比保持 选择题 : 主观题 = 6 : 4。
              </template>
            </div>
            <div class="bank-note">仅纳入本地规则完整整理的四选一单选题（有答案与解析）；多选/多空、待核对及选项异常题不参与自动判分，因此可用题量略少于入库总数。</div>
          </div>

          <div v-else-if="setup.scope === 'bank_category'" class="scope-detail bank-detail">
            <div v-if="!bankParts.length" class="scope-tip warn">
              题目仓库暂无可用于组卷的选择题，请先到「题库」页上传题目册 PDF 与对应解析册 PDF。
            </div>
            <template v-else>
              <div class="bank-select-row">
                <div class="bank-field">
                  <label class="cfg-label" for="exam-bank-part">分类（科目）</label>
                  <select id="exam-bank-part" v-model="setup.bankPart" class="cfg-select" @change="setup.bankChapter = ''">
                    <option v-for="p in bankParts" :key="p.part_code" :value="p.part_code">{{ p.part_name }}（{{ p.count }} 道可抽）</option>
                  </select>
                </div>
                <div class="bank-field">
                  <label class="cfg-label" for="exam-bank-chapter">章节（可选，留空表示整个科目）</label>
                  <select id="exam-bank-chapter" v-model="setup.bankChapter" class="cfg-select">
                    <option value="">全部章节（{{ selectedBankPart?.count || 0 }} 道可抽）</option>
                    <option v-for="c in bankChapters" :key="c.chapter_uid" :value="c.chapter_uid">第{{ c.chapter_key }}章 {{ c.chapter_title }}（{{ c.count }} 道可抽）</option>
                  </select>
                </div>
              </div>
              <div class="bank-stat-line">
                <span class="bank-pill total">所选分类可用 <b>{{ bankAvailableCount }}</b> 道</span>
                <span class="bank-pill pick">本卷随机抽取 <b>{{ requiredChoiceCount }}</b> 道选择题</span>
                <span class="bank-pill ai">主观题 {{ selectedDuration?.subjective || 0 }} 道由 AI 按同一分类与难度生成</span>
              </div>
              <div class="scope-tip" :class="{ warn: bankInsufficient }">
                <template v-if="bankInsufficient">
                  所选分类只有 {{ bankAvailableCount }} 道可用选择题，不足本卷所需 {{ requiredChoiceCount }} 道。请扩大章节/科目范围、缩短考试时长，或先导入更多题库题目。
                </template>
                <template v-else>
                  将在「{{ selectedBankPart?.part_name }}<template v-if="setup.bankChapter"> · 第{{ bankChapters.find(c => c.chapter_uid === setup.bankChapter)?.chapter_key }}章 {{ bankChapters.find(c => c.chapter_uid === setup.bankChapter)?.chapter_title }}</template>」范围内<b>随机抽取 {{ requiredChoiceCount }} 道选择题</b>；主观题由 AI 根据该范围生成，题量配比保持 6 : 4。
                </template>
              </div>
              <div class="bank-note">题库题目没有单独难度标签：难度选项主要影响主观题的出题深度与评分要求；选择题从所选分类中随机抽取。</div>
            </template>
          </div>

          <div v-else-if="setup.scope === 'manual'" class="scope-detail manual-box">
            <div class="manual-tools">
              <input v-model="pickerSearch" class="cfg-input" type="text" placeholder="搜索知识点名称 / 描述 / 目录…" />
              <select v-model="pickerDirFilter" class="cfg-select small">
                <option value="all">全部目录</option>
                <option v-for="d in options.directories" :key="d.id" :value="d.id">{{ d.name }}（{{ d.node_count }}）</option>
              </select>
              <button type="button" class="btn small" :disabled="!pickerItems.length" @click="selectAllFiltered">全选当前筛选</button>
              <button type="button" class="btn small" :disabled="!selectedIds.length" @click="clearSelection">清空选择</button>
            </div>
            <div class="picker-list">
              <label v-for="kp in pickerItems" :key="kp.id" class="picker-item" :class="{ checked: selectedIds.includes(kp.id) }">
                <input type="checkbox" :checked="selectedIds.includes(kp.id)" @change="toggleKp(kp.id)" />
                <span class="kp-name">{{ kp.name }}</span>
                <span class="kp-dir">{{ kp.directory_name }}</span>
                <span class="kp-cat">{{ kp.category }}</span>
              </label>
              <div v-if="!pickerItems.length" class="picker-empty">没有符合条件的知识点，试试更换关键词或目录。</div>
            </div>
            <div class="picker-foot">已选 <b>{{ selectedIds.length }}</b> 个知识点<span v-if="selectedIds.length === 0">（至少选择 1 个）</span></div>
          </div>
        </section>

        <!-- 2. 难度 -->
        <section class="cfg-section">
          <div class="cfg-title"><span class="step">2</span> 考试难度 <small>不同难度对应不同的出题深度与干扰强度</small></div>
          <div class="diff-grid">
            <button
              v-for="d in options.difficulties" :key="d.key" type="button"
              class="diff-card" :class="[{ active: setup.difficulty === d.key }, 'diff-' + d.key]"
              @click="setup.difficulty = d.key"
            >
              <strong>{{ d.label }}</strong>
              <span>{{ d.desc }}</span>
            </button>
          </div>
          <div v-if="isBankScope" class="bank-note diff-note">当前为题目仓库抽题：选择题直接来自题库（随机抽取），难度主要作用于 AI 生成的主观题与评分要求。</div>
        </section>

        <!-- 3. 时长 -->
        <section class="cfg-section">
          <div class="cfg-title"><span class="step">3</span> 考试时长 <small>不同时长对应不同题量，选择题 : 主观题 = 6 : 4</small></div>
          <div class="dur-grid">
            <button
              v-for="d in options.durations" :key="d.minutes" type="button"
              class="dur-card" :class="{ active: setup.duration === d.minutes }"
              @click="setup.duration = d.minutes"
            >
              <div class="dur-label">{{ d.label }}</div>
              <div class="dur-minutes">{{ d.minutes }} 分钟</div>
              <div class="dur-break">
                <span>选择题 {{ d.choice }} 题</span>
                <span>主观题 {{ d.subjective }} 题</span>
              </div>
              <div class="dur-total">共 {{ d.total }} 题 · 满分 {{ d.choice * options.choice_score + d.subjective * options.subjective_score }} 分</div>
            </button>
          </div>
        </section>

        <div class="gen-bar">
          <div v-if="selectedDuration" class="gen-summary">
            <span class="sum-chip">共 <b>{{ selectedDuration.total }}</b> 题</span>
            <span class="sum-chip">选择 {{ selectedDuration.choice }} · 主观 {{ selectedDuration.subjective }}（<b>6:4</b>）</span>
            <span class="sum-chip">选择每题 {{ options.choice_score }} 分 · 主观每题 {{ options.subjective_score }} 分</span>
            <span class="sum-chip">满分 <b>{{ selectedTotalScore }}</b> 分</span>
            <span v-if="isBankScope" class="sum-chip bank">选题来源：题目仓库 · {{ setup.scope === 'bank_random' ? '随机抽题' : '按分类抽题' }}</span>
          </div>
          <button class="btn primary big" :disabled="!canGenerate || generating" @click="handleGenerate">
            <span v-if="generating" class="spinner small"></span>{{ generating ? (isBankScope ? '正在组卷…' : 'AI 正在出题…') : (isBankScope ? '生成模拟卷（题库抽题）' : 'AI 生成模拟卷') }}
          </button>
        </div>
        <div v-if="generating" class="gen-progress">
          <template v-if="isBankScope">
            正在从题目仓库随机抽取 {{ requiredChoiceCount }} 道选择题，并生成 {{ selectedDuration?.subjective || 0 }} 道主观题（{{ durationLabel(setup.duration) }} · {{ diffLabel(setup.difficulty) }}，共 {{ selectedDuration?.total || 0 }} 题）。题量较大时可能需要 1~2 分钟，请耐心等待…
          </template>
          <template v-else>
            正在根据所选范围与难度出题（{{ durationLabel(setup.duration) }} · {{ diffLabel(setup.difficulty) }}，共 {{ selectedDuration?.total || 0 }} 题）。题量较大时可能需要 1~2 分钟，请耐心等待…
          </template>
        </div>
        <div v-if="generationError" class="gen-error">{{ generationError }}</div>
      </div>

      <!-- 历史试卷 -->
      <div class="history-block">
        <div class="history-head">
          <strong>历史试卷</strong>
          <span class="history-count">{{ history.length }} 份</span>
        </div>
        <div v-if="!history.length" class="history-empty">还没有模拟卷，先在上方生成一张吧。</div>
        <div v-for="h in history" :key="h.id" class="history-item">
          <div class="hi-main">
            <div class="hi-title">{{ h.title }}</div>
            <div class="hi-meta">
              <span class="hi-status" :class="'st-' + h.status">{{ statusLabel(h.status) }}</span>
              {{ paperModeLabel(h.mode) }} · {{ h.created_at }} · 共 {{ h.total_questions }} 题
            </div>
          </div>
          <div v-if="h.status === 'submitted'" class="hi-score">
            <strong>{{ h.score }}</strong><span>/ {{ h.max_score }} · {{ h.percentage }}%</span>
          </div>
          <div class="hi-actions">
            <button v-if="h.status === 'submitted'" class="btn small primary" @click="openHistoryExam(h.id)">查看成绩与解析</button>
            <button v-else-if="h.status === 'ready'" class="btn small" @click="openHistoryExam(h.id)">开始答题</button>
            <button v-else class="btn small primary" @click="openHistoryExam(h.id)">继续答题</button>
            <button class="btn small danger-ghost" @click="askDeleteHistory(h)">删除</button>
          </div>
        </div>
      </div>
    </div>

    <!-- ============================ 待开始（试卷须知） ============================ -->
    <div v-else-if="stage === 'ready' && exam" class="exam-scroll">
      <div class="ready-card">
        <div class="ready-badge">模拟卷已生成</div>
        <h2>{{ exam.title }}</h2>
        <p class="ready-sub">请阅读以下考试须知，点击「开始考试」后计时立即启动且不可暂停。</p>
        <div class="ready-grid">
          <div class="ready-item"><span>出题范围</span><strong>{{ exam.scope_label }}</strong></div>
          <div class="ready-item"><span>难度</span><strong>{{ diffLabel(exam.difficulty) }}</strong></div>
          <div class="ready-item"><span>考试时长</span><strong>{{ durationLabel(exam.duration_minutes) }}（{{ exam.duration_minutes }} 分钟）</strong></div>
          <div class="ready-item"><span>总题量</span><strong>{{ exam.total_questions }} 题</strong></div>
          <div class="ready-item"><span>选择题</span><strong>{{ exam.choice_count }} 题 × {{ exam.choice_score }} 分 = {{ exam.choice_count * exam.choice_score }} 分</strong></div>
          <div class="ready-item"><span>主观题</span><strong>{{ exam.subjective_count }} 题 × {{ exam.subjective_score }} 分 = {{ exam.subjective_count * exam.subjective_score }} 分</strong></div>
          <div class="ready-item"><span>试卷满分</span><strong class="hl">{{ exam.total_score }} 分</strong></div>
          <div class="ready-item"><span>出题方式</span><strong>{{ paperModeLabel(exam.mode) }}</strong></div>
        </div>
        <div class="ready-rules">
          <div class="rule-title">考试规则</div>
          <ul>
            <li>共 {{ exam.total_questions }} 题，题型配比 选择题 : 主观题 = 6 : 4（{{ exam.choice_count }} 题 : {{ exam.subjective_count }} 题）。</li>
            <li v-if="exam.scope && exam.scope.startsWith('bank_')">选择题从「题目仓库」随机抽取（{{ exam.scope === 'bank_category' ? '按所选分类' : '从全部可用题' }}）；主观题由 AI 按相同范围与难度生成，保持 6 : 4 配比。</li>
            <li>考试限时 {{ exam.duration_minutes }} 分钟，开始后页面显示倒计时；时间到会自动交卷。</li>
            <li>交卷后系统自动判分：选择题按标准答案判分，主观题由 AI/评分要点自动评阅，并给出逐题解析、参考答案与改进反馈。</li>
            <li>答题过程中会自动保存进度；考试开始后不可暂停计时，交卷后不可修改答案。</li>
          </ul>
        </div>
        <div class="ready-actions">
          <button class="btn primary big" :disabled="starting" @click="handleStart">
            <span v-if="starting" class="spinner small"></span>{{ starting ? '正在开始…' : '开始考试' }}
          </button>
          <button class="btn" :disabled="starting" @click="discardReadyExam">放弃本卷，重新设置</button>
        </div>
      </div>
    </div>

    <!-- ============================ 考试进行中 ============================ -->
    <div v-else-if="stage === 'active' && exam" class="exam-active">
      <div class="exam-statusbar">
        <div class="es-title">
          <span class="es-name">{{ exam.title }}</span>
          <span class="es-tag">{{ diffLabel(exam.difficulty) }}</span>
          <span class="es-tag">{{ paperModeLabel(exam.mode) }}</span>
        </div>
        <div class="es-right">
          <div class="timer" :class="{ warn: remaining <= 600 && remaining > 300, danger: remaining <= 300 }">
            <span class="timer-label">剩余时间</span>
            <strong class="timer-value">{{ fmtTime(remaining) }}</strong>
          </div>
          <button class="btn primary" :disabled="submitting" @click="confirmSubmit = true">交卷</button>
        </div>
      </div>

      <div v-if="submitError" class="submit-error">
        <span>{{ submitError }}</span>
        <button class="btn small" @click="submitCurrent(remaining <= 0)">重试交卷</button>
      </div>

      <div class="exam-body">
        <main class="q-area">
          <template v-if="currentQuestion">
            <div class="q-meta">
              <span class="q-no">第 {{ currentIndex + 1 }} / {{ questions.length }} 题</span>
              <span class="q-type" :class="currentQuestion.type">{{ currentQuestion.type === 'choice' ? '选择题' : '主观题' }}</span>
              <span class="q-score">{{ currentQuestion.score }} 分</span>
              <span class="kp-chip" :title="'本题对应知识点'">知识点：{{ currentQuestion.knowledge_point_name }}</span>
            </div>
            <div class="q-stem">{{ currentIndex + 1 }}. {{ currentQuestion.stem || '（题干为图片，请结合下方图片作答）' }}</div>
            <div v-if="stemImages(currentQuestion).length" class="q-stem-images">
              <div v-for="img in stemImages(currentQuestion)" :key="img.id" class="exam-img-card">
                <img :src="img.url" :alt="img.original_name || '题干图片'" @click="previewImage = img" />
                <button type="button" class="img-zoom-btn" @click="previewImage = img">放大</button>
              </div>
            </div>

            <div v-if="currentQuestion.type === 'choice'" class="options">
              <div class="options-caption">选项（展开式 · 点击选择，带图片的选项可放大查看）</div>
              <div
                v-for="(opt, oi) in currentQuestion.options" :key="oi"
                class="opt-card" :class="{ selected: answers[currentQuestion.id] === LETTERS[oi] }"
                role="button" tabindex="0" @click="selectChoice(LETTERS[oi])"
                @keydown.enter.prevent="selectChoice(LETTERS[oi])" @keydown.space.prevent="selectChoice(LETTERS[oi])"
              >
                <span class="opt-key">{{ LETTERS[oi] }}</span>
                <div class="opt-body">
                  <span v-if="opt || !optionImages(currentQuestion, LETTERS[oi]).length" class="opt-text">{{ opt || '（选项为图片，请查看下方图片）' }}</span>
                  <div v-if="optionImages(currentQuestion, LETTERS[oi]).length" class="opt-images">
                    <div v-for="img in optionImages(currentQuestion, LETTERS[oi])" :key="img.id" class="exam-img-card option-img">
                      <img :src="img.url" :alt="img.original_name || ('选项' + LETTERS[oi] + '图片')" />
                      <button type="button" class="img-zoom-btn" @click.stop="previewImage = img">放大</button>
                    </div>
                  </div>
                </div>
                <span v-if="answers[currentQuestion.id] === LETTERS[oi]" class="opt-selected-mark">已选</span>
              </div>
            </div>

            <div v-else class="subjective-box">
              <textarea
                class="subj-input"
                :value="answers[currentQuestion.id] || ''"
                rows="9"
                placeholder="请在这里输入你的作答…（建议结合课程资料分点作答，覆盖关键概念、关系或例证）"
                @input="onSubjectiveInput"
              ></textarea>
              <div class="subj-hint">
                <span>主观题满分 {{ currentQuestion.score }} 分，交卷后由 AI 自动评阅并给出参考答案、评分要点与解析。</span>
                <span>已输入 {{ String(answers[currentQuestion.id] || '').length }} 字</span>
              </div>
            </div>

            <div class="q-footer">
              <button class="btn" :disabled="currentIndex === 0" @click="goToQuestion(currentIndex - 1)">← 上一题</button>
              <button class="btn" :disabled="currentIndex >= questions.length - 1" @click="goToQuestion(currentIndex + 1)">下一题 →</button>
              <button v-if="currentIndex === questions.length - 1" class="btn primary" :disabled="submitting" @click="confirmSubmit = true">检查并交卷</button>
            </div>
          </template>
        </main>

        <aside class="answer-sheet">
          <div class="as-head">
            <strong>答题卡</strong>
            <span>已答 <b>{{ answeredCount }}</b> / {{ questions.length }}</span>
          </div>
          <div class="as-grid">
            <button
              v-for="(q, i) in questions" :key="q.id" type="button"
              class="as-btn" :class="{ answered: isAnswered(q.id), current: i === currentIndex, subj: q.type === 'subjective' }"
              :title="`第 ${i + 1} 题 · ${q.type === 'choice' ? '选择题' : '主观题'}`"
              @click="goToQuestion(i)"
            >{{ i + 1 }}</button>
          </div>
          <div class="as-legend">
            <span><i class="lg answered"></i>已答</span>
            <span><i class="lg"></i>未答</span>
            <span><i class="lg current"></i>当前</span>
          </div>
          <div class="as-stats">
            <div><span>选择题</span><b>{{ answeredChoiceCount }} / {{ exam.choice_count }}</b></div>
            <div><span>主观题</span><b>{{ answeredSubjectiveCount }} / {{ exam.subjective_count }}</b></div>
          </div>
          <button class="btn primary as-submit" :disabled="submitting" @click="confirmSubmit = true">交卷并自动判分</button>
          <p class="as-tip">时间到将自动交卷并判分；交卷后不可修改答案。</p>
        </aside>
      </div>
    </div>

    <!-- ============================ 成绩与解析 ============================ -->
    <div v-else-if="stage === 'result' && exam && exam.result" class="exam-scroll">
      <div class="result-top">
        <div class="score-ring" :style="scoreRingStyle(exam.result.percentage)">
          <div class="score-ring-inner">
            <span class="ring-num">{{ exam.result.percentage }}<small>%</small></span>
            <span class="ring-label">得分率</span>
          </div>
        </div>
        <div class="result-main">
          <h2>{{ exam.title }}</h2>
          <div class="result-tags">
            <span class="tag">{{ diffLabel(exam.difficulty) }}</span>
            <span class="tag">{{ durationLabel(exam.duration_minutes) }}</span>
            <span class="tag">{{ exam.total_questions }} 题</span>
            <span class="tag">{{ paperModeLabel(exam.mode) }}</span>
            <span class="tag accent">{{ gradingModeLabel(exam.result.grading_mode) }}</span>
            <span v-if="exam.auto_submitted" class="tag danger">时间到 · 自动交卷</span>
          </div>
          <div class="result-stats">
            <div class="rstat"><span>总得分</span><strong>{{ exam.result.total_score }}<small> / {{ exam.result.max_score }}</small></strong></div>
            <div class="rstat"><span>选择题得分</span><strong>{{ exam.result.choice_score }}<small> / {{ exam.result.choice_max_score }}</small></strong></div>
            <div class="rstat"><span>选择题正确</span><strong>{{ exam.result.choice_correct }}<small> / {{ exam.result.choice_count }} 题</small></strong></div>
            <div class="rstat"><span>主观题得分</span><strong>{{ exam.result.subjective_score }}<small> / {{ exam.result.subjective_max_score }}</small></strong></div>
            <div class="rstat"><span>答题用时</span><strong>{{ fmtTimeSpan(exam.time_spent_seconds) }}</strong></div>
            <div class="rstat"><span>交卷时间</span><strong class="small">{{ exam.submitted_at || '—' }}</strong></div>
          </div>
          <div class="result-actions">
            <button class="btn primary" @click="resetToSetup">再组一套模拟卷</button>
          </div>
        </div>
      </div>

      <div class="result-toolbar">
        <div class="result-filters">
          <button class="filter-btn" :class="{ active: resultFilter === 'all' }" @click="resultFilter = 'all'">全部题目（{{ resultQuestions.length }}）</button>
          <button class="filter-btn" :class="{ active: resultFilter === 'choice' }" @click="resultFilter = 'choice'">选择题（{{ exam.result.choice_count }}）</button>
          <button class="filter-btn" :class="{ active: resultFilter === 'subjective' }" @click="resultFilter = 'subjective'">主观题（{{ exam.result.subjective_count }}）</button>
          <button class="filter-btn wrong" :class="{ active: resultFilter === 'wrong' }" @click="resultFilter = 'wrong'">只看错题 / 未满分（{{ wrongCount }}）</button>
        </div>
        <span class="review-hint">以下为逐题自动判分结果、参考答案与解析</span>
      </div>

      <div class="result-list">
        <div v-if="!filteredResultQuestions.length" class="no-wrong">没有符合条件的题目，太棒了！</div>
        <div
          v-for="q in filteredResultQuestions" :key="q.id"
          class="review-card" :class="{ wrong: isResultWrong(q), partial: q.type === 'subjective' && !isResultWrong(q) }"
        >
          <div class="rv-head">
            <span class="rv-no">第 {{ q.index }} 题</span>
            <span class="q-type" :class="q.type">{{ q.type === 'choice' ? '选择题' : '主观题' }}</span>
            <span class="rv-kp">知识点：{{ q.knowledge_point_name }}</span>
            <span class="rv-score" :class="{ zero: Number(q.score_awarded) === 0, full: Number(q.score_awarded) >= Number(q.max_score) }">
              得分 <b>{{ q.score_awarded }}</b> / {{ q.max_score }}
              <template v-if="q.type === 'choice'"> · {{ q.is_correct ? '正确' : '错误' }}</template>
            </span>
          </div>
          <div class="rv-stem">{{ q.stem || '（题干为图片，见下方图片）' }}</div>
          <div v-if="stemImages(q).length" class="rv-images rv-stem-images">
            <div v-for="img in stemImages(q)" :key="img.id" class="exam-img-card review-img">
              <img :src="img.url" :alt="img.original_name || '题干图片'" @click="previewImage = img" />
              <button type="button" class="img-zoom-btn" @click="previewImage = img">放大</button>
            </div>
          </div>

          <!-- 选择题回顾 -->
          <template v-if="q.type === 'choice'">
            <div class="rv-options">
              <div v-for="(opt, oi) in q.options" :key="oi" class="rv-opt" :class="resultOptionClass(q, LETTERS[oi])">
                <span class="rv-opt-key">{{ LETTERS[oi] }}</span>
                <div class="rv-opt-body">
                  <span v-if="opt || !optionImages(q, LETTERS[oi]).length" class="rv-opt-text">{{ opt || '（选项为图片，见下方图片）' }}</span>
                  <div v-if="optionImages(q, LETTERS[oi]).length" class="rv-images">
                    <div v-for="img in optionImages(q, LETTERS[oi])" :key="img.id" class="exam-img-card review-img">
                      <img :src="img.url" :alt="img.original_name || ('选项' + LETTERS[oi] + '图片')" @click="previewImage = img" />
                      <button type="button" class="img-zoom-btn" @click="previewImage = img">放大</button>
                    </div>
                  </div>
                </div>
                <span v-if="LETTERS[oi] === q.answer" class="rv-opt-flag correct">正确答案</span>
                <span v-if="LETTERS[oi] === q.user_answer && LETTERS[oi] !== q.answer" class="rv-opt-flag wrong">你的选择</span>
              </div>
            </div>
            <div class="rv-answer-line">
              你的答案：<b :class="q.is_correct ? 'ok' : 'bad'">{{ q.user_answer || '未作答' }}</b>
              <span class="sep">·</span>
              正确答案：<b class="ok">{{ q.answer }}</b>
              <span class="sep">·</span>
              {{ q.feedback }}
            </div>
          </template>

          <!-- 主观题回顾 -->
          <template v-else>
            <div class="rv-block your">
              <div class="rv-block-title">你的作答</div>
              <div class="rv-user-text">{{ q.user_answer || '未作答' }}</div>
            </div>
            <div class="rv-block feedback">
              <div class="rv-block-title">
                自动评阅反馈
                <span class="method-tag">{{ q.grading_method === 'llm' ? 'AI 大模型评阅' : q.grading_method === 'blank' ? '未作答' : '离线关键词评阅' }}</span>
              </div>
              <div>{{ q.feedback }}</div>
            </div>
            <div class="rv-block ref">
              <div class="rv-block-title">参考答案</div>
              <div class="rv-ref-text">{{ q.reference_answer }}</div>
              <div v-if="q.key_points && q.key_points.length" class="key-points">
                <span class="kp-label">评分要点</span>
                <span v-for="(kp, ki) in q.key_points" :key="ki" class="kp-point">{{ ki + 1 }}. {{ kp }}</span>
              </div>
            </div>
          </template>

          <div class="rv-explanation">
            <span class="exp-tag">解析</span>
            <span>{{ q.explanation || (explanationImages(q).length ? '（详细解析见下方图片）' : '（无文字解析）') }}</span>
          </div>
          <div v-if="explanationImages(q).length" class="rv-images rv-exp-images">
            <div v-for="img in explanationImages(q)" :key="img.id" class="exam-img-card review-img">
              <img :src="img.url" :alt="img.original_name || '解析图片'" @click="previewImage = img" />
              <button type="button" class="img-zoom-btn" @click="previewImage = img">放大</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="stage !== 'setup'" class="exam-center">
      <div class="exam-error-box">
        <div>没有找到可显示的试卷，可能已被删除。</div>
        <button class="btn primary" @click="resetToSetup">返回模拟考试</button>
      </div>
    </div>

    <!-- Toast -->
    <div class="toast-wrap">
      <transition name="toast">
        <div v-if="toast.show" class="toast" :class="toast.kind">{{ toast.text }}</div>
      </transition>
    </div>

    <!-- 交卷确认 -->
    <div v-if="confirmSubmit && !submitting" class="exam-overlay" @click.self="confirmSubmit = false">
      <div class="exam-modal">
        <h3>确认交卷？</h3>
        <div class="confirm-summary">
          <div><span>已作答</span><b>{{ answeredCount }} / {{ questions.length }} 题</b></div>
          <div v-if="unansweredCount > 0" class="warn-text"><span>未作答</span><b>{{ unansweredCount }} 题</b></div>
          <div><span>剩余时间</span><b>{{ fmtTime(remaining) }}</b></div>
        </div>
        <p class="confirm-tip">
          {{ unansweredCount > 0 ? `还有 ${unansweredCount} 题未作答，未作答题目将按 0 分计算。` : '所有题目均已作答。' }}
          交卷后将立即自动判分并给出解析，且不能修改答案。
        </p>
        <div class="modal-actions">
          <button class="btn" :disabled="submitting" @click="confirmSubmit = false">继续答题</button>
          <button class="btn primary" :disabled="submitting" @click="submitCurrent(false)">确认交卷并判分</button>
        </div>
      </div>
    </div>

    <!-- 题目图片放大预览 -->
    <div v-if="previewImage" class="preview-overlay" @click="previewImage = null">
      <div class="preview-inner" @click.stop>
        <img :src="previewImage.url" :alt="previewImage.original_name || '题目图片'" />
        <div class="preview-bar">
          <span>{{ previewImage.original_name || '题目图片' }}</span>
          <button class="btn small" @click="previewImage = null">关闭</button>
        </div>
      </div>
    </div>

    <!-- 判分中遮罩 -->
    <div v-if="submitting" class="exam-overlay busy-overlay">
      <div class="busy-card">
        <span class="spinner"></span>
        <div>
          <div class="busy-title">正在自动判分并生成解析…</div>
          <div class="busy-sub">选择题即时判分，主观题由 AI / 评分要点自动评阅，请稍候…</div>
        </div>
      </div>
    </div>

    <!-- 删除历史确认 -->
    <div v-if="deleteTarget" class="exam-overlay" @click.self="deleteTarget = null">
      <div class="exam-modal small">
        <h3>删除试卷？</h3>
        <p class="confirm-tip">确定删除「{{ deleteTarget.title }}」吗？该试卷的答题记录与成绩将一并删除，且不可恢复。</p>
        <div class="modal-actions">
          <button class="btn" @click="deleteTarget = null">取消</button>
          <button class="btn danger-solid" @click="doDeleteHistory">确定删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.exam-view {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #f4f6fa;
}
.exam-center {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #64748b;
  font-size: 13.5px;
  padding: 30px;
}
.exam-error-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  padding: 24px 30px;
  color: #b91c1c;
  line-height: 1.7;
}

/* 通用按钮（组件内） */
.btn {
  height: 34px;
  padding: 0 14px;
  border: 1px solid #dbe0e7;
  background: #fff;
  color: #334155;
  border-radius: 9px;
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, border-color 0.15s;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
}
.btn:hover:not(:disabled) { background: #f1f5f9; border-color: #cbd5e1; }
.btn:disabled { opacity: 0.48; cursor: not-allowed; }
.btn.primary { background: linear-gradient(135deg, #3b82f6, #2563eb); border-color: transparent; color: #fff; font-weight: 600; }
.btn.primary:hover:not(:disabled) { background: linear-gradient(135deg, #2f74ec, #1d4ed8); }
.btn.big { height: 42px; padding: 0 24px; font-size: 14px; border-radius: 11px; }
.btn.small { height: 29px; padding: 0 10px; font-size: 12px; border-radius: 8px; }
.btn.danger-ghost { color: #b91c1c; }
.btn.danger-solid { background: #dc2626; border-color: transparent; color: #fff; font-weight: 600; }
.btn.danger-solid:hover { background: #b91c1c; }

.spinner {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 2.5px solid #dbeafe;
  border-top-color: #2563eb;
  animation: spin 0.8s linear infinite;
  display: inline-block;
  flex: none;
}
.spinner.small { width: 14px; height: 14px; border-width: 2px; }
@keyframes spin { to { transform: rotate(360deg); } }

/* 滚动区域 */
.exam-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 22px 26px 44px;
}

/* ===== 组卷设置 ===== */
.exam-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.exam-hero h2 { margin: 0 0 6px; font-size: 22px; color: #0f172a; }
.exam-hero p { margin: 0; font-size: 13px; color: #64748b; line-height: 1.6; }
.hero-pills { display: flex; flex-wrap: wrap; gap: 6px; }
.hero-pill {
  font-size: 11.5px;
  color: #475569;
  background: #fff;
  border: 1px solid #e2e8f0;
  padding: 4px 10px;
  border-radius: 999px;
}
.hero-pill.ratio { color: #1d4ed8; background: #eff6ff; border-color: #dbeafe; font-weight: 600; }

.setup-card {
  background: #fff;
  border: 1px solid #e6eaf1;
  border-radius: 16px;
  box-shadow: 0 4px 18px rgba(15, 23, 42, 0.05);
  padding: 20px 22px 22px;
}
.cfg-section { padding-bottom: 16px; margin-bottom: 16px; border-bottom: 1px dashed #e8edf4; }
.cfg-title { display: flex; align-items: center; gap: 8px; font-size: 14.5px; font-weight: 700; color: #1e293b; margin-bottom: 12px; flex-wrap: wrap; }
.cfg-title small { font-size: 12px; font-weight: 400; color: #94a3b8; }
.step {
  width: 22px; height: 22px;
  display: inline-grid; place-items: center;
  border-radius: 50%;
  background: #eff6ff; color: #2563eb;
  font-size: 12px; font-weight: 700;
}
.cfg-label { font-size: 12px; color: #64748b; display: block; margin-bottom: 5px; }
.cfg-select {
  height: 36px; padding: 0 10px;
  border: 1px solid #dbe0e7; border-radius: 9px;
  background: #fafbfc; font: inherit; font-size: 13px; color: #334155;
  outline: none; min-width: 240px; max-width: 100%;
}
.cfg-select:focus { border-color: #93c5fd; background: #fff; }
.cfg-select.small { min-width: 120px; height: 34px; font-size: 12.5px; }
.cfg-input {
  flex: 1; min-width: 180px; height: 34px; padding: 0 11px;
  border: 1px solid #dbe0e7; border-radius: 9px;
  background: #fafbfc; font: inherit; font-size: 12.5px; color: #1f2329; outline: none;
}
.cfg-input:focus { border-color: #93c5fd; background: #fff; }

.scope-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; }
.scope-card {
  grid-column: span 2;
  display: flex; align-items: flex-start; gap: 10px;
  padding: 12px 12px; border: 1.5px solid #e2e8f0; border-radius: 12px;
  background: #fbfcfd; text-align: left; cursor: pointer; font-family: inherit;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}
.scope-card.bank-card { grid-column: span 3; background: #fcfdff; }
.scope-card:hover { border-color: #bfdbfe; background: #fff; }
.scope-card.active { border-color: #3b82f6; background: #eff6ff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.scope-ico {
  flex: none; width: 30px; height: 30px; border-radius: 9px;
  display: grid; place-items: center; font-size: 11.5px; font-weight: 700; color: #fff;
}
.scope-ico.sm { background: linear-gradient(135deg, #22c55e, #16a34a); }
.scope-ico.dir { background: linear-gradient(135deg, #3b82f6, #2563eb); }
.scope-ico.glb { background: linear-gradient(135deg, #8b5cf6, #7c3aed); }
.scope-ico.bkr { background: linear-gradient(135deg, #14b8a6, #0d9488); }
.scope-ico.bkc { background: linear-gradient(135deg, #f59e0b, #d97706); }
.scope-card strong { display: block; font-size: 13px; color: #1e293b; margin-bottom: 3px; line-height: 1.4; }
.scope-card span { display: block; font-size: 11.5px; color: #64748b; line-height: 1.55; }
.scope-detail { margin-top: 12px; padding: 12px 14px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 11px; }
.scope-tip { margin-top: 7px; font-size: 12.5px; color: #475569; line-height: 1.65; }
.scope-tip.warn { color: #b45309; }
.bank-stat-line { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }
.bank-pill { font-size: 11.5px; color: #475569; background: #fff; border: 1px solid #e2e8f0; border-radius: 999px; padding: 4px 10px; line-height: 1.5; }
.bank-pill b { color: #1d4ed8; font-size: 13px; }
.bank-pill.pick { color: #047857; background: #ecfdf5; border-color: #a7f3d0; }
.bank-pill.pick b { color: #047857; }
.bank-pill.ai { color: #6d28d9; background: #f5f3ff; border-color: #ddd6fe; }
.bank-select-row { display: grid; grid-template-columns: 1fr 1.3fr; gap: 12px; margin-bottom: 10px; }
.bank-field { display: flex; flex-direction: column; }
.bank-field .cfg-select { width: 100%; box-sizing: border-box; }
.bank-note { margin-top: 7px; font-size: 11.5px; color: #94a3b8; line-height: 1.65; }
.bank-note.diff-note { margin-top: 9px; padding: 8px 10px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 9px; }

.manual-tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
.picker-list {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 6px;
  max-height: 220px; overflow-y: auto;
  padding: 4px; border: 1px solid #e6eaf1; border-radius: 10px; background: #fff;
}
.picker-item {
  display: flex; align-items: center; gap: 6px;
  padding: 6px 8px; border: 1px solid transparent; border-radius: 8px; cursor: pointer;
  font-size: 12.5px; color: #334155; background: #fbfcfd;
}
.picker-item:hover { background: #f1f5f9; }
.picker-item.checked { background: #eff6ff; border-color: #bfdbfe; color: #1d4ed8; }
.picker-item input { accent-color: #2563eb; flex: none; margin: 0; }
.kp-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; flex: 1; }
.kp-dir { flex: none; font-size: 10.5px; color: #64748b; background: #eef2f7; padding: 1px 6px; border-radius: 5px; max-width: 92px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kp-cat { flex: none; font-size: 10.5px; color: #7c3aed; }
.picker-empty { grid-column: 1 / -1; text-align: center; padding: 18px; color: #94a3b8; font-size: 12.5px; }
.picker-foot { margin-top: 8px; font-size: 12px; color: #64748b; }
.picker-foot b { color: #2563eb; }

.diff-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.diff-card {
  padding: 11px 13px; border: 1.5px solid #e2e8f0; border-radius: 12px;
  background: #fbfcfd; text-align: left; cursor: pointer; font-family: inherit;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}
.diff-card strong { display: block; font-size: 13.5px; margin-bottom: 3px; }
.diff-card span { display: block; font-size: 11.5px; color: #64748b; line-height: 1.55; }
.diff-easy strong { color: #15803d; }
.diff-medium strong { color: #b45309; }
.diff-hard strong { color: #b91c1c; }
.diff-card:hover { background: #fff; border-color: #cbd5e1; }
.diff-card.active { border-color: #3b82f6; background: #eff6ff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }

.dur-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.dur-card {
  padding: 12px 12px 11px; border: 1.5px solid #e2e8f0; border-radius: 12px;
  background: #fbfcfd; text-align: left; cursor: pointer; font-family: inherit;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}
.dur-card:hover { background: #fff; border-color: #bfdbfe; }
.dur-card.active { border-color: #3b82f6; background: #eff6ff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.dur-label { font-size: 15px; font-weight: 800; color: #1e293b; }
.dur-minutes { font-size: 11.5px; color: #64748b; margin-top: 1px; }
.dur-break { display: flex; flex-direction: column; gap: 2px; margin-top: 8px; font-size: 12px; color: #334155; }
.dur-break span { position: relative; padding-left: 12px; }
.dur-break span::before { content: ''; position: absolute; left: 0; top: 6px; width: 6px; height: 6px; border-radius: 50%; background: #3b82f6; }
.dur-break span:nth-child(2)::before { background: #8b5cf6; }
.dur-total { margin-top: 8px; padding-top: 7px; border-top: 1px dashed #dbe4ee; font-size: 11px; color: #64748b; }

.gen-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
  padding-top: 4px;
}
.gen-summary { display: flex; flex-wrap: wrap; gap: 6px; }
.sum-chip { font-size: 11.5px; color: #475569; background: #f1f5f9; border-radius: 8px; padding: 5px 9px; }
.sum-chip b { color: #1d4ed8; }
.sum-chip.bank { color: #6d28d9; background: #f5f3ff; }
.gen-progress { margin-top: 10px; font-size: 12.5px; color: #2563eb; background: #eff6ff; border: 1px solid #dbeafe; border-radius: 9px; padding: 9px 12px; line-height: 1.65; }
.gen-error { margin-top: 10px; font-size: 12.5px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 9px; padding: 9px 12px; line-height: 1.6; }

/* 历史 */
.history-block { margin-top: 20px; background: #fff; border: 1px solid #e6eaf1; border-radius: 14px; padding: 16px 18px; }
.history-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.history-head strong { font-size: 14.5px; color: #1e293b; }
.history-count { font-size: 11.5px; color: #64748b; background: #f1f5f9; padding: 1px 8px; border-radius: 999px; }
.history-empty { font-size: 12.5px; color: #94a3b8; padding: 10px 0; }
.history-item { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 4px; border-top: 1px solid #f1f5f9; }
.history-item:first-of-type { border-top: 0; }
.hi-main { flex: 1; min-width: 200px; }
.hi-title { font-size: 13.5px; font-weight: 600; color: #1e293b; word-break: break-word; }
.hi-meta { margin-top: 3px; font-size: 11.5px; color: #94a3b8; line-height: 1.6; display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }
.hi-status { font-size: 10.5px; padding: 1px 7px; border-radius: 999px; }
.hi-status.st-ready { background: #f1f5f9; color: #64748b; }
.hi-status.st-active { background: #fff7ed; color: #c2410c; }
.hi-status.st-submitted { background: #ecfdf5; color: #047857; }
.hi-score { display: flex; align-items: baseline; gap: 4px; color: #475569; }
.hi-score strong { font-size: 19px; color: #1d4ed8; }
.hi-score span { font-size: 11.5px; color: #64748b; }
.hi-actions { display: flex; gap: 6px; }

/* ===== 待开始须知 ===== */
.ready-card { max-width: 820px; margin: 8px auto 0; background: #fff; border: 1px solid #e6eaf1; border-radius: 18px; padding: 26px 28px 24px; box-shadow: 0 6px 24px rgba(15, 23, 42, 0.06); }
.ready-badge { display: inline-block; font-size: 11.5px; color: #047857; background: #ecfdf5; border: 1px solid #a7f3d0; padding: 2px 10px; border-radius: 999px; margin-bottom: 10px; }
.ready-card h2 { margin: 0 0 6px; font-size: 20px; color: #0f172a; line-height: 1.45; word-break: break-word; }
.ready-sub { margin: 0 0 18px; font-size: 13px; color: #64748b; line-height: 1.65; }
.ready-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px 18px; padding: 14px 16px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 12px; }
.ready-item { display: flex; flex-direction: column; gap: 3px; }
.ready-item span { font-size: 11.5px; color: #94a3b8; }
.ready-item strong { font-size: 13.5px; color: #1e293b; line-height: 1.5; word-break: break-word; }
.ready-item strong.hl { color: #1d4ed8; font-size: 16px; }
.ready-rules { margin-top: 16px; padding: 13px 16px; background: #eff6ff; border: 1px solid #dbeafe; border-radius: 12px; }
.rule-title { font-size: 13px; font-weight: 700; color: #1d4ed8; margin-bottom: 6px; }
.ready-rules ul { margin: 0; padding-left: 18px; color: #334155; font-size: 12.5px; line-height: 1.85; }
.ready-actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 20px; }

/* ===== 考试中 ===== */
.exam-active { flex: 1; min-height: 0; display: flex; flex-direction: column; background: #f4f6fa; }
.exam-statusbar {
  flex: none;
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  padding: 10px 18px; background: #fff; border-bottom: 1px solid #e6e8eb;
}
.es-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.es-name { font-size: 14px; font-weight: 700; color: #1e293b; word-break: break-word; }
.es-tag { font-size: 11px; color: #475569; background: #f1f5f9; border-radius: 999px; padding: 2px 9px; white-space: nowrap; }
.es-right { display: flex; align-items: center; gap: 12px; margin-left: auto; }
.timer { display: flex; align-items: baseline; gap: 7px; padding: 5px 12px; border-radius: 10px; background: #eff6ff; border: 1px solid #dbeafe; }
.timer-label { font-size: 11.5px; color: #64748b; }
.timer-value { font-family: Consolas, 'Courier New', monospace; font-size: 19px; color: #1d4ed8; letter-spacing: 0.02em; }
.timer.warn { background: #fffbeb; border-color: #fde68a; }
.timer.warn .timer-value { color: #b45309; }
.timer.danger { background: #fef2f2; border-color: #fecaca; animation: pulse 1.4s infinite; }
.timer.danger .timer-value { color: #dc2626; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.72; } }

.submit-error { flex: none; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 18px; font-size: 12.5px; color: #b91c1c; background: #fef2f2; border-bottom: 1px solid #fecaca; }
.exam-body { flex: 1; min-height: 0; display: flex; gap: 18px; padding: 18px 22px 22px; overflow: hidden; }
.q-area {
  flex: 1; min-width: 0; overflow-y: auto;
  background: #fff; border: 1px solid #e6eaf1; border-radius: 16px;
  padding: 22px 26px 24px; box-shadow: 0 4px 16px rgba(15, 23, 42, 0.04);
  display: flex; flex-direction: column;
}
.q-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.q-no { font-size: 13px; font-weight: 700; color: #1e293b; }
.q-type { font-size: 11px; padding: 2px 9px; border-radius: 999px; font-weight: 600; }
.q-type.choice { color: #1d4ed8; background: #eff6ff; }
.q-type.subjective { color: #7c3aed; background: #f5f3ff; }
.q-score { font-size: 11.5px; color: #64748b; }
.kp-chip { font-size: 11px; color: #475569; background: #f1f5f9; border-radius: 999px; padding: 2px 9px; margin-left: auto; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.q-stem { font-size: 16px; font-weight: 600; color: #0f172a; line-height: 1.8; margin-bottom: 14px; word-break: break-word; white-space: pre-wrap; }
.q-stem-images { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
.exam-img-card { position: relative; display: inline-flex; flex-direction: column; border: 1px solid #dbe4ee; border-radius: 10px; overflow: hidden; background: #fff; }
.exam-img-card img { display: block; max-width: 280px; max-height: 210px; object-fit: contain; background: #fff; cursor: zoom-in; }
.exam-img-card.option-img img { max-width: 240px; max-height: 170px; }
.exam-img-card.review-img img { max-width: 240px; max-height: 170px; }
.img-zoom-btn {
  align-self: flex-end; border: 0; background: #f1f5f9; color: #475569; font-size: 10.5px;
  padding: 2px 8px; cursor: pointer; font-family: inherit; width: 100%; text-align: right;
}
.img-zoom-btn:hover { background: #dbeafe; color: #1d4ed8; }
.options-caption { font-size: 11.5px; color: #94a3b8; margin-bottom: 1px; }
.options { display: flex; flex-direction: column; gap: 10px; }
.opt-card {
  display: flex; align-items: flex-start; gap: 11px; text-align: left; width: 100%; box-sizing: border-box;
  padding: 12px 14px; border: 1.5px solid #e2e8f0; border-radius: 12px;
  background: #fbfcfd; cursor: pointer; font-family: inherit; font-size: 14px; color: #334155; line-height: 1.65;
  transition: border-color 0.15s, background 0.15s, box-shadow 0.15s;
}
.opt-card:hover { border-color: #93c5fd; background: #fff; }
.opt-card:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }
.opt-card.selected { border-color: #3b82f6; background: #eff6ff; color: #1e3a8a; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.opt-key {
  flex: none; width: 26px; height: 26px; border-radius: 50%;
  display: grid; place-items: center; font-size: 12.5px; font-weight: 700;
  background: #fff; border: 1.5px solid #cbd5e1; color: #475569; margin-top: 1px;
}
.opt-card.selected .opt-key { background: #2563eb; border-color: #2563eb; color: #fff; }
.opt-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
.opt-text { display: block; min-width: 0; word-break: break-word; padding-top: 1px; white-space: pre-wrap; }
.opt-images { display: flex; flex-wrap: wrap; gap: 8px; }
.opt-selected-mark { flex: none; font-size: 10.5px; color: #1d4ed8; background: #dbeafe; border-radius: 999px; padding: 1px 8px; margin-top: 2px; font-weight: 600; white-space: nowrap; }
.subjective-box { display: flex; flex-direction: column; gap: 8px; }
.subj-input {
  width: 100%; box-sizing: border-box; resize: vertical; min-height: 190px;
  padding: 13px 14px; border: 1.5px solid #dbe0e7; border-radius: 12px;
  background: #fbfcfd; font: inherit; font-size: 14px; line-height: 1.75; color: #1f2329; outline: none;
}
.subj-input:focus { border-color: #3b82f6; background: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.1); }
.subj-hint { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; font-size: 11.5px; color: #94a3b8; line-height: 1.65; }
.q-footer { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-top: auto; padding-top: 22px; }
.q-footer .btn.primary { margin-left: auto; }

.answer-sheet {
  flex: none; width: 232px; align-self: flex-start;
  background: #fff; border: 1px solid #e6eaf1; border-radius: 16px; padding: 16px 15px;
  box-shadow: 0 4px 16px rgba(15, 23, 42, 0.04);
  max-height: 100%; overflow-y: auto;
}
.as-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 10px; }
.as-head strong { font-size: 13.5px; color: #1e293b; }
.as-head span { font-size: 11.5px; color: #64748b; }
.as-head b { color: #2563eb; }
.as-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; }
.as-btn {
  height: 32px; border: 1.5px solid #dbe0e7; border-radius: 8px; background: #fff;
  font-size: 12px; font-weight: 600; color: #475569; cursor: pointer; font-family: inherit; padding: 0;
  transition: all 0.12s;
}
.as-btn:hover { border-color: #93c5fd; color: #1d4ed8; }
.as-btn.subj { border-bottom-left-radius: 2px; border-bottom-right-radius: 2px; }
.as-btn.answered { background: #eff6ff; border-color: #93c5fd; color: #1d4ed8; }
.as-btn.current { background: #2563eb; border-color: #2563eb; color: #fff; box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.16); }
.as-legend { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; font-size: 10.5px; color: #94a3b8; }
.as-legend span { display: inline-flex; align-items: center; gap: 4px; }
.lg { width: 10px; height: 10px; border-radius: 3px; border: 1px solid #cbd5e1; background: #fff; display: inline-block; }
.lg.answered { background: #dbeafe; border-color: #93c5fd; }
.lg.current { background: #2563eb; border-color: #2563eb; }
.as-stats { margin-top: 12px; padding-top: 10px; border-top: 1px solid #f1f5f9; display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: #64748b; }
.as-stats div { display: flex; justify-content: space-between; }
.as-stats b { color: #334155; }
.as-submit { width: 100%; margin-top: 12px; height: 38px; }
.as-tip { margin: 9px 0 0; font-size: 10.5px; color: #94a3b8; line-height: 1.65; text-align: center; }

/* ===== 成绩与解析 ===== */
.result-top {
  display: flex; gap: 24px; align-items: center; flex-wrap: wrap;
  background: #fff; border: 1px solid #e6eaf1; border-radius: 16px; padding: 22px 24px;
  box-shadow: 0 4px 18px rgba(15, 23, 42, 0.05);
}
.score-ring { width: 132px; height: 132px; border-radius: 50%; display: grid; place-items: center; flex: none; }
.score-ring-inner {
  width: 104px; height: 104px; border-radius: 50%; background: #fff;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
}
.ring-num { font-size: 26px; font-weight: 800; color: #1d4ed8; line-height: 1.1; }
.ring-num small { font-size: 13px; font-weight: 600; margin-left: 1px; }
.ring-label { font-size: 11px; color: #94a3b8; margin-top: 3px; }
.result-main { flex: 1; min-width: 260px; }
.result-main h2 { margin: 0 0 8px; font-size: 19px; color: #0f172a; line-height: 1.45; word-break: break-word; }
.result-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }
.tag { font-size: 11px; padding: 2px 9px; border-radius: 999px; background: #f1f5f9; color: #475569; }
.tag.accent { background: #eff6ff; color: #1d4ed8; }
.tag.danger { background: #fef2f2; color: #b91c1c; }
.result-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px 18px; padding: 12px 14px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 11px; }
.rstat { display: flex; flex-direction: column; gap: 2px; }
.rstat span { font-size: 11px; color: #94a3b8; }
.rstat strong { font-size: 17px; font-weight: 700; color: #1e293b; line-height: 1.4; }
.rstat strong small { font-size: 11.5px; font-weight: 500; color: #64748b; }
.rstat strong.small { font-size: 12.5px; font-weight: 500; color: #475569; padding-top: 4px; }
.result-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }

.result-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin: 18px 0 10px; }
.result-filters { display: flex; flex-wrap: wrap; gap: 6px; }
.filter-btn {
  height: 30px; padding: 0 11px; border: 1px solid #dbe0e7; border-radius: 999px;
  background: #fff; color: #475569; font-size: 12px; cursor: pointer; font-family: inherit;
}
.filter-btn:hover { border-color: #93c5fd; color: #1d4ed8; }
.filter-btn.active { background: #2563eb; border-color: #2563eb; color: #fff; font-weight: 600; }
.filter-btn.wrong.active { background: #dc2626; border-color: #dc2626; }
.review-hint { font-size: 11.5px; color: #94a3b8; }

.result-list { display: flex; flex-direction: column; gap: 14px; }
.no-wrong { text-align: center; padding: 36px 20px; color: #16a34a; background: #fff; border: 1px solid #bbf7d0; border-radius: 14px; font-size: 14px; }
.review-card {
  background: #fff; border: 1px solid #e6eaf1; border-left: 4px solid #16a34a; border-radius: 13px;
  padding: 16px 20px 16px; box-shadow: 0 3px 12px rgba(15, 23, 42, 0.04);
}
.review-card.wrong { border-left-color: #dc2626; }
.review-card.partial { border-left-color: #f59e0b; }
.rv-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
.rv-no { font-size: 13.5px; font-weight: 800; color: #1e293b; }
.rv-kp { font-size: 11px; color: #64748b; background: #f1f5f9; padding: 2px 8px; border-radius: 999px; }
.rv-score { margin-left: auto; font-size: 12px; color: #64748b; }
.rv-score b { font-size: 14px; color: #b45309; }
.rv-score.zero b { color: #dc2626; }
.rv-score.full b { color: #15803d; }
.rv-stem { font-size: 14.5px; font-weight: 600; color: #1e293b; line-height: 1.75; margin-bottom: 12px; word-break: break-word; white-space: pre-wrap; }
.rv-images { display: flex; flex-wrap: wrap; gap: 8px; }
.rv-stem-images { margin: -4px 0 12px; }
.rv-exp-images { margin-top: 8px; }
.rv-options { display: flex; flex-direction: column; gap: 7px; margin-bottom: 10px; }
.rv-opt {
  display: flex; align-items: flex-start; gap: 9px; padding: 8px 11px;
  border: 1px solid #e6eaf1; border-radius: 9px; background: #fafbfc;
  font-size: 13px; color: #475569; line-height: 1.65;
}
.rv-opt-key {
  flex: none; width: 23px; height: 23px; border-radius: 50%; display: grid; place-items: center;
  font-size: 11.5px; font-weight: 700; background: #fff; border: 1px solid #cbd5e1; color: #64748b; margin-top: 1px;
}
.rv-opt-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 7px; }
.rv-opt-text { display: block; min-width: 0; word-break: break-word; white-space: pre-wrap; }
.rv-opt.opt-correct { background: #f0fdf4; border-color: #86efac; color: #166534; }
.rv-opt.opt-correct .rv-opt-key { background: #16a34a; border-color: #16a34a; color: #fff; }
.rv-opt.opt-wrong { background: #fef2f2; border-color: #fca5a5; color: #991b1b; }
.rv-opt.opt-wrong .rv-opt-key { background: #dc2626; border-color: #dc2626; color: #fff; }
.rv-opt-flag { flex: none; font-size: 10.5px; padding: 1px 7px; border-radius: 999px; white-space: nowrap; margin-top: 2px; }
.rv-opt-flag.correct { background: #16a34a; color: #fff; }
.rv-opt-flag.wrong { background: #dc2626; color: #fff; }
.rv-answer-line { font-size: 12.5px; color: #475569; line-height: 1.8; margin-bottom: 10px; }
.rv-answer-line .sep { margin: 0 6px; color: #cbd5e1; }
.rv-answer-line b.ok { color: #15803d; }
.rv-answer-line b.bad { color: #dc2626; }

.rv-block { border-radius: 10px; padding: 10px 12px; margin-bottom: 9px; font-size: 12.5px; line-height: 1.75; color: #475569; word-break: break-word; }
.rv-block.your { background: #f8fafc; border: 1px solid #e6eaf1; }
.rv-block.feedback { background: #fffbeb; border: 1px solid #fde68a; color: #78350f; }
.rv-block.ref { background: #f0f9ff; border: 1px solid #bae6fd; color: #0c4a6e; }
.rv-block-title { display: flex; align-items: center; gap: 8px; font-size: 12px; font-weight: 700; margin-bottom: 4px; color: inherit; }
.method-tag { font-size: 10.5px; font-weight: 500; background: rgba(255, 255, 255, 0.7); border: 1px solid #fde68a; color: #92400e; border-radius: 999px; padding: 1px 7px; }
.rv-user-text { white-space: pre-wrap; }
.rv-ref-text { white-space: pre-wrap; }
.key-points { display: flex; flex-direction: column; gap: 3px; margin-top: 8px; padding-top: 8px; border-top: 1px dashed #bae6fd; font-size: 12px; }
.kp-label { font-weight: 700; color: #075985; }
.kp-point { color: #0c4a6e; }

.rv-explanation {
  display: flex; gap: 8px; align-items: flex-start;
  margin-top: 10px; padding: 10px 12px; background: #f8fafc; border: 1px solid #e6eaf1; border-radius: 10px;
  font-size: 12.5px; line-height: 1.8; color: #475569; white-space: pre-wrap; word-break: break-word;
}
.exp-tag {
  flex: none; font-size: 11px; font-weight: 700; color: #fff; background: #2563eb;
  border-radius: 6px; padding: 2px 7px; margin-top: 1px;
}

/* Toast */
.toast-wrap { position: absolute; bottom: 20px; left: 50%; transform: translateX(-50%); z-index: 30; pointer-events: none; }
.toast {
  padding: 9px 18px; border-radius: 10px; font-size: 13px;
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.18); max-width: 80vw; text-align: center;
}
.toast.ok { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.toast.err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.toast-enter-active, .toast-leave-active { transition: opacity 0.2s, transform 0.2s; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translateY(6px); }

/* 弹窗 / 遮罩 */
.exam-overlay {
  position: absolute;
  inset: 0;
  z-index: 40;
  background: rgba(15, 23, 42, 0.38);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 18px;
}
.exam-modal {
  width: 430px; max-width: 100%; max-height: 92%; overflow-y: auto;
  background: #fff; border-radius: 16px; padding: 20px 22px;
  box-shadow: 0 22px 56px rgba(15, 23, 42, 0.28);
}
.exam-modal.small { width: 370px; }
.exam-modal h3 { margin: 0 0 12px; font-size: 17px; color: #0f172a; }
.confirm-summary { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; background: #f8fafc; border: 1px solid #e8edf4; border-radius: 10px; font-size: 12.5px; }
.confirm-summary div { display: flex; justify-content: space-between; color: #475569; }
.confirm-summary b { color: #1e293b; }
.confirm-summary .warn-text b { color: #b45309; }
.confirm-tip { margin: 12px 0 0; font-size: 12.5px; color: #64748b; line-height: 1.75; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }

.busy-overlay { background: rgba(255, 255, 255, 0.86); z-index: 45; }

/* 题目图片大图预览 */
.preview-overlay { position: fixed; inset: 0; z-index: 120; background: rgba(15, 23, 42, 0.78); display: flex; align-items: center; justify-content: center; padding: 22px; }
.preview-inner { display: flex; flex-direction: column; align-items: center; gap: 10px; max-width: 94vw; max-height: 94vh; }
.preview-inner > img { max-width: 90vw; max-height: 82vh; object-fit: contain; background: #fff; border-radius: 12px; box-shadow: 0 20px 60px rgba(0, 0, 0, 0.4); }
.preview-bar { display: flex; align-items: center; gap: 12px; font-size: 12px; color: #e2e8f0; max-width: 90vw; }
.preview-bar span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.busy-card { display: flex; align-items: center; gap: 14px; padding: 20px 24px; background: #fff; border: 1px solid #dbeafe; border-radius: 14px; box-shadow: 0 12px 34px rgba(15, 23, 42, 0.12); }
.busy-card .spinner { width: 22px; height: 22px; border-width: 3px; }
.busy-title { font-size: 14.5px; font-weight: 700; color: #1e293b; margin-bottom: 3px; }
.busy-sub { font-size: 12px; color: #64748b; line-height: 1.6; }

/* 响应式 */
@media (max-width: 980px) {
  .scope-grid, .diff-grid { grid-template-columns: 1fr; }
  .scope-card, .scope-card.bank-card { grid-column: auto; }
  .bank-select-row { grid-template-columns: 1fr; }
  .dur-grid { grid-template-columns: repeat(2, 1fr); }
  .result-stats { grid-template-columns: repeat(2, 1fr); }
  .exam-body { flex-direction: column; overflow-y: auto; }
  .q-area { overflow: visible; flex: none; }
  .answer-sheet { width: 100%; order: -1; align-self: stretch; }
  .as-grid { grid-template-columns: repeat(10, 1fr); }
}
@media (max-width: 640px) {
  .exam-scroll { padding: 14px 12px 30px; }
  .setup-card { padding: 14px 13px; }
  .ready-card { padding: 18px 15px; }
  .ready-grid { grid-template-columns: 1fr; }
  .result-top { padding: 16px 14px; gap: 14px; }
  .result-stats { grid-template-columns: 1fr 1fr; }
  .review-card { padding: 13px 13px; }
  .dur-grid { grid-template-columns: 1fr 1fr; }
  .as-grid { grid-template-columns: repeat(8, 1fr); }
}
</style>
