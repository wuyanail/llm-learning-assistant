<script setup>
import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  getGraph, extractGraphAsync, uploadGraphFileAsync, clearGraph, searchGraph,
  createDirectory, renameDirectory, deleteDirectory,
  submitGraphDirectoryShare, withdrawGraphDirectoryShare,
  createNode, updateNode, deleteNode,
  createEdge, updateEdge, deleteEdge,
  getNodeExplanation, generateNodeExplanation,
} from '../api'
import { jobState, refreshJobs, addLocalJob, isJobActive } from '../jobs'

const emit = defineEmits(['ask'])
const props = defineProps({ user: { type: Object, default: null } })

const graph = ref({ nodes: [], edges: [] })
const documents = ref([])
const directories = ref([]) // 分类目录列表（含每个目录的 node_count / edge_count / kind / share_status / can_edit）
const currentDirectoryId = ref('') // 当前选中的分类目录
const currentDirInfo = computed(() => directories.value.find((d) => d.id === currentDirectoryId.value) || null)
const canEditCurrent = computed(() => !!currentDirInfo.value?.can_edit)
const isAdmin = computed(() => props.user?.role === 'admin')
const loading = ref(true)
const extracting = ref(false)
const extractSource = ref('')
const uploading = ref(false)
const uploadInput = ref(null)
const uploadStatus = ref('')
const graphJobs = computed(() => jobState.jobs.filter((j) => j.kind === 'graph_upload' || j.kind === 'graph_extract').slice(0, 5))
const hasActiveGraphJobs = computed(() => graphJobs.value.some(isJobActive))
const stageEl = ref(null)
const selected = ref(null) // { kind: 'node' | 'edge', id }
const toast = ref({ show: false, text: '', kind: 'ok' })
const modal = ref(null)
const confirmState = ref(null)

let toastTimer = null

const CATEGORIES = ['概念', '方法', '技术', '工具', '其他']
const RELATIONS = ['包含', '属于', '基于', '依赖', '使用', '组成', '用于', '相关']

// 关键词搜索状态
const searchQuery = ref('')
const searchScope = ref('current') // 'current' 当前目录 | 'global' 全局
const searchResults = ref([])
const searchOpen = ref(false)
const searching = ref(false)
const searchError = ref('')
let searchTimer = null
let searchSeq = 0

const currentDirectory = computed(() => directories.value.find((d) => d.id === currentDirectoryId.value) || null)
const currentDirName = computed(() => currentDirectory.value?.name || '')
const searchTokens = computed(() => searchQuery.value.trim().toLowerCase().split(/\s+/).filter(Boolean))

// AI 图文讲解（小窗）状态
const explain = ref(null) // 后端返回：{ status, explanation, limit, char_count, mode, generated_at }
const explainLoading = ref(false)
const explainError = ref('')
let explainSeq = 0
const explainReady = computed(() => explain.value?.status === 'ready' && !!explain.value?.explanation)
const explainModeLabel = computed(() => (explain.value?.mode === 'llm' ? '大模型生成' : '离线智能模板'))
const EXPLAIN_ICON_PATHS = {
  definition: 'M4 5a2 2 0 0 1 2-2h5v16H6a2 2 0 0 0-2 2V5zm16 0a2 2 0 0 0-2-2h-5v16h5a2 2 0 0 1 2 2V5z',
  idea: 'M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.2 1 2V17h6v-.3c0-.8.4-1.5 1-2A7 7 0 0 0 12 2z',
  steps: 'M9 6h12M9 12h12M9 18h12M4 6h.01M4 12h.01M4 18h.01',
  example: 'M12 3l9 4.5-9 4.5-9-4.5L12 3zM3 12l9 4.5 9-4.5M3 16.5L12 21l9-4.5',
  link: 'M10 13a5 5 0 0 0 7.1.4l2.5-2.5a5 5 0 0 0-7.1-7.1l-1.4 1.4M14 11a5 5 0 0 0-7.1-.4L4.4 13.1a5 5 0 0 0 7.1 7.1l1.4-1.4',
  tip: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM9.5 12.5l1.8 1.8 3.5-3.8',
  flash: 'M13 2L3 14h6l-1 8 10-12h-6l1-8z',
}

function explainIconPath(icon) {
  return EXPLAIN_ICON_PATHS[icon] || EXPLAIN_ICON_PATHS.idea
}

function explainCoverStyle(category) {
  const base = colorFor(category)
  return { background: `linear-gradient(135deg, ${base} 0%, #1e293b 100%)` }
}

// ------------------------------------------------------------ 布局与仿真
const size = reactive({ w: 800, h: 560 })
const pos = reactive({}) // nodeId -> { x, y, vx, vy }
const view = reactive({ scale: 1, tx: 0, ty: 0 })

let rafId = null
let alpha = 1
let fittedOnce = false
let dragging = null
let panning = null
let resizeObserver = null

const groupTransform = computed(() => `translate(${view.tx} ${view.ty}) scale(${view.scale})`)

const nodeMap = computed(() => {
  const m = {}
  for (const n of graph.value.nodes) m[n.id] = n
  return m
})

const degreeMap = computed(() => {
  const m = {}
  for (const e of graph.value.edges) {
    m[e.source_id] = (m[e.source_id] || 0) + 1
    m[e.target_id] = (m[e.target_id] || 0) + 1
  }
  return m
})

const categories = computed(() => {
  const list = []
  for (const n of graph.value.nodes) {
    const c = n.category || '概念'
    if (!list.includes(c)) list.push(c)
  }
  return list
})

const renderEdges = computed(() => {
  const out = []
  for (const e of graph.value.edges) {
    const geo = edgeGeom(e)
    if (geo) out.push({ ...e, geo })
  }
  return out
})

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v))
}

function radiusOf(n) {
  if (!n) return 12
  const d = degreeMap.value[n.id] || 0
  return 11 + Math.min(d, 8) * 1.6
}

function edgeGeom(e) {
  const a = pos[e.source_id]
  const b = pos[e.target_id]
  if (!a || !b) return null
  const ra = radiusOf(nodeMap.value[e.source_id])
  const rb = radiusOf(nodeMap.value[e.target_id])
  let dx = b.x - a.x
  let dy = b.y - a.y
  const d = Math.hypot(dx, dy) || 1
  const ux = dx / d
  const uy = dy / d
  const pad = 4
  return {
    x1: a.x + ux * (ra + pad),
    y1: a.y + uy * (ra + pad),
    x2: b.x - ux * (rb + pad + 3),
    y2: b.y - uy * (rb + pad + 3),
    // 关系标签放在中点沿法线偏移一点，避免压线
    lx: (a.x + b.x) / 2 - uy * 9,
    ly: (a.y + b.y) / 2 + ux * 9 + 3.5,
  }
}

function ensurePositions(reset = false) {
  const nodes = graph.value.nodes
  const cx = size.w / 2
  const cy = size.h / 2
  const valid = new Set(nodes.map((n) => n.id))
  for (const k of Object.keys(pos)) {
    if (!valid.has(k)) delete pos[k]
  }
  nodes.forEach((n, i) => {
    if (reset || !pos[n.id]) {
      const angle = (i / Math.max(nodes.length, 1)) * Math.PI * 2 + Math.random() * 0.5
      const r = nodes.length <= 1 ? 0 : 36 + Math.sqrt(i) * 22 + Math.random() * 40
      pos[n.id] = {
        x: cx + Math.cos(angle) * r,
        y: cy + Math.sin(angle) * r,
        vx: 0,
        vy: 0,
      }
    }
  })
}

function step() {
  const nodes = graph.value.nodes
  const edges = graph.value.edges
  const n = nodes.length
  if (!n) return
  const cx = size.w / 2
  const cy = size.h / 2

  const fx = {}
  const fy = {}
  for (const nd of nodes) {
    fx[nd.id] = 0
    fy[nd.id] = 0
  }

  // 1) 节点间斥力
  const REP = 5200
  for (let i = 0; i < n; i++) {
    const a = pos[nodes[i].id]
    if (!a) continue
    for (let j = i + 1; j < n; j++) {
      const b = pos[nodes[j].id]
      if (!b) continue
      let dx = b.x - a.x
      let dy = b.y - a.y
      let d2 = dx * dx + dy * dy
      if (d2 < 1) {
        dx = Math.random() - 0.5
        dy = Math.random() - 0.5
        d2 = 1
      }
      const d = Math.sqrt(d2)
      const f = (alpha * REP) / Math.max(d2, 420)
      const ux = dx / d
      const uy = dy / d
      const ia = nodes[i].id
      const ib = nodes[j].id
      fx[ia] -= ux * f
      fy[ia] -= uy * f
      fx[ib] += ux * f
      fy[ib] += uy * f
    }
  }

  // 2) 关系弹簧
  const SPRING = 0.018
  const REST = 125
  for (const e of edges) {
    const a = pos[e.source_id]
    const b = pos[e.target_id]
    if (!a || !b) continue
    const dx = b.x - a.x
    const dy = b.y - a.y
    const d = Math.hypot(dx, dy) || 1
    const f = alpha * SPRING * (d - REST)
    const ux = dx / d
    const uy = dy / d
    fx[e.source_id] += ux * f
    fy[e.source_id] += uy * f
    fx[e.target_id] -= ux * f
    fy[e.target_id] -= uy * f
  }

  // 3) 向心力 + 阻尼更新
  for (const nd of nodes) {
    const p = pos[nd.id]
    if (!p) continue
    if (dragging && dragging.id === nd.id) {
      p.vx = 0
      p.vy = 0
      continue
    }
    fx[nd.id] += alpha * 0.008 * (cx - p.x)
    fy[nd.id] += alpha * 0.008 * (cy - p.y)
    p.vx = (p.vx + fx[nd.id]) * 0.8
    p.vy = (p.vy + fy[nd.id]) * 0.8
    const sp = Math.hypot(p.vx, p.vy)
    const MAX_SPEED = 18
    if (sp > MAX_SPEED) {
      p.vx *= MAX_SPEED / sp
      p.vy *= MAX_SPEED / sp
    }
    p.x += p.vx
    p.y += p.vy
  }

  if (dragging) {
    alpha = Math.max(alpha, 0.12)
  } else {
    alpha *= 0.985
    if (alpha < 0.018) {
      alpha = 0
      if (!fittedOnce && !panning) {
        fittedOnce = true
        fitView()
      }
    }
  }
}

function frame() {
  rafId = null
  if (!graph.value.nodes.length) return
  if (alpha <= 0 && !dragging) return
  step()
  if ((alpha > 0 || dragging) && rafId == null) rafId = requestAnimationFrame(frame)
}

function startSim(minAlpha = 0) {
  if (minAlpha > 0) alpha = Math.max(alpha, minAlpha)
  if (rafId == null && graph.value.nodes.length) rafId = requestAnimationFrame(frame)
}

function stopSim() {
  if (rafId != null) {
    cancelAnimationFrame(rafId)
    rafId = null
  }
}

function fitView() {
  const nodes = graph.value.nodes
  if (!nodes.length) {
    view.scale = 1
    view.tx = 0
    view.ty = 0
    return
  }
  let minX = Infinity
  let maxX = -Infinity
  let minY = Infinity
  let maxY = -Infinity
  for (const n of nodes) {
    const p = pos[n.id]
    if (!p) continue
    minX = Math.min(minX, p.x)
    maxX = Math.max(maxX, p.x)
    minY = Math.min(minY, p.y)
    maxY = Math.max(maxY, p.y)
  }
  if (!isFinite(minX)) return
  // 详细信息面板占右侧约 310px，可用绘图区略向左偏
  const availW = Math.max(260, size.w - 320)
  const bw = Math.max(maxX - minX, 80) + 190
  const bh = Math.max(maxY - minY, 80) + 190
  const s = clamp(Math.min(availW / bw, size.h / bh), 0.3, 1.15)
  const cx = (minX + maxX) / 2
  const cy = (minY + maxY) / 2
  view.scale = s
  view.tx = availW / 2 + 10 - cx * s
  view.ty = size.h / 2 - cy * s
}

function zoomBy(f) {
  const ns = clamp(view.scale * f, 0.25, 3)
  const cx = size.w / 2
  const cy = size.h / 2
  view.tx = cx - (cx - view.tx) * (ns / view.scale)
  view.ty = cy - (cy - view.ty) * (ns / view.scale)
  view.scale = ns
}

function onWheel(e) {
  const rect = stageEl.value?.getBoundingClientRect()
  if (!rect) return
  const mx = e.clientX - rect.left
  const my = e.clientY - rect.top
  const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1
  const ns = clamp(view.scale * factor, 0.25, 3)
  view.tx = mx - (mx - view.tx) * (ns / view.scale)
  view.ty = my - (my - view.ty) * (ns / view.scale)
  view.scale = ns
}

function screenToWorld(clientX, clientY) {
  const rect = stageEl.value.getBoundingClientRect()
  return {
    x: (clientX - rect.left - view.tx) / view.scale,
    y: (clientY - rect.top - view.ty) / view.scale,
  }
}

// ------------------------------------------------------------ 交互：平移 / 拖拽节点
function onStageDown(e) {
  if (e.button !== 0) return
  searchOpen.value = false
  panning = {
    pointerId: e.pointerId,
    startX: e.clientX,
    startY: e.clientY,
    tx: view.tx,
    ty: view.ty,
    moved: false,
  }
  try {
    e.currentTarget.setPointerCapture(e.pointerId)
  } catch { /* ignore */ }
}

function onStageMove(e) {
  if (!panning || panning.pointerId !== e.pointerId) return
  const dx = e.clientX - panning.startX
  const dy = e.clientY - panning.startY
  if (Math.abs(dx) > 2 || Math.abs(dy) > 2) panning.moved = true
  view.tx = panning.tx + dx
  view.ty = panning.ty + dy
}

function onStageUp(e) {
  if (!panning || panning.pointerId !== e.pointerId) return
  if (!panning.moved) selected.value = null
  panning = null
}

function onNodeDown(e, node) {
  if (e.button !== 0) return
  e.stopPropagation()
  selectNode(node)
  const p = pos[node.id]
  if (!p) return
  const pt = screenToWorld(e.clientX, e.clientY)
  dragging = {
    id: node.id,
    pointerId: e.pointerId,
    offsetX: p.x - pt.x,
    offsetY: p.y - pt.y,
  }
  try {
    e.currentTarget.setPointerCapture(e.pointerId)
  } catch { /* ignore */ }
  alpha = Math.max(alpha, 0.5)
  startSim()
}

function onNodeMove(e) {
  if (!dragging || dragging.pointerId !== e.pointerId) return
  const p = pos[dragging.id]
  if (!p) return
  const pt = screenToWorld(e.clientX, e.clientY)
  p.x = pt.x + dragging.offsetX
  p.y = pt.y + dragging.offsetY
  p.vx = 0
  p.vy = 0
  alpha = Math.max(alpha, 0.25)
  startSim()
}

function onNodeUp(e) {
  if (!dragging || dragging.pointerId !== e.pointerId) return
  try {
    e.currentTarget.releasePointerCapture(e.pointerId)
  } catch { /* ignore */ }
  dragging = null
  alpha = Math.max(alpha, 0.15)
  startSim()
}

// ------------------------------------------------------------ 选中与详情
const selectedNode = computed(() => {
  if (!selected.value || selected.value.kind !== 'node') return null
  return nodeMap.value[selected.value.id] || null
})

const selectedEdge = computed(() => {
  if (!selected.value || selected.value.kind !== 'edge') return null
  return graph.value.edges.find((e) => e.id === selected.value.id) || null
})

const selectedNodeEdges = computed(() => {
  const n = selectedNode.value
  if (!n) return []
  const out = []
  for (const e of graph.value.edges) {
    if (e.source_id === n.id) {
      const other = nodeMap.value[e.target_id]
      if (other) out.push({ ...e, outgoing: true, other })
    } else if (e.target_id === n.id) {
      const other = nodeMap.value[e.source_id]
      if (other) out.push({ ...e, outgoing: false, other })
    }
  }
  return out
})

function selectNode(node) {
  selected.value = { kind: 'node', id: node.id }
}

function selectEdge(edge) {
  selected.value = { kind: 'edge', id: edge.id }
}

function focusNode(id) {
  if (nodeMap.value[id]) selected.value = { kind: 'node', id }
}

function isNodeSelected(id) {
  return selected.value?.kind === 'node' && selected.value.id === id
}

function isEdgeSelected(id) {
  return selected.value?.kind === 'edge' && selected.value.id === id
}

function nodeName(id) {
  return nodeMap.value[id]?.name || '（已删除）'
}

function dirName(id) {
  return directories.value.find((d) => d.id === id)?.name || '未知目录'
}

// ------------------------------------------------------------ 颜色
const FIXED_COLORS = {
  概念: '#3b82f6',
  方法: '#8b5cf6',
  技术: '#10b981',
  工具: '#f59e0b',
  其他: '#94a3b8',
}
const PALETTE = ['#0ea5e9', '#d946ef', '#f97316', '#14b8a6', '#ef4444', '#6366f1', '#84cc16', '#ec4899']

function colorFor(category) {
  const key = category || '概念'
  if (FIXED_COLORS[key]) return FIXED_COLORS[key]
  let h = 0
  for (const ch of String(key)) h = (h * 31 + ch.codePointAt(0)) >>> 0
  return PALETTE[h % PALETTE.length]
}

// ------------------------------------------------------------ 数据加载 / 提示
function errMsg(e) {
  return e?.response?.data?.detail || e?.message || '请求失败'
}

function showToast(text, kind = 'ok') {
  toast.value = { show: true, text, kind }
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toast.value.show = false
  }, 3600)
}

function applyGraph(data, relayout = false) {
  if (Array.isArray(data.directories)) directories.value = data.directories
  if (data.directory_id && data.directory_id !== currentDirectoryId.value) {
    currentDirectoryId.value = data.directory_id
  }
  graph.value = { nodes: data.nodes || [], edges: data.edges || [] }
  if (data.documents) documents.value = data.documents
  if (relayout) fittedOnce = false
  ensurePositions(relayout)
  // 清理已失效的选中项
  if (selected.value) {
    if (selected.value.kind === 'node' && !nodeMap.value[selected.value.id]) selected.value = null
    if (selected.value.kind === 'edge' && !graph.value.edges.some((e) => e.id === selected.value.id)) selected.value = null
  }
  if (!graph.value.nodes.length) {
    alpha = 0
    stopSim()
    if (relayout) {
      view.scale = 1
      view.tx = 0
      view.ty = 0
    }
    return
  }
  alpha = relayout ? 1 : Math.max(alpha, 0.8)
  startSim()
  if (searchOpen.value && searchQuery.value.trim()) runSearch()
}

async function loadGraph(relayout = false) {
  try {
    const r = await getGraph(currentDirectoryId.value || undefined)
    applyGraph(r.data, relayout)
  } catch (e) {
    showToast('加载图谱失败：' + errMsg(e), 'err')
  } finally {
    loading.value = false
  }
}

async function switchDirectory(id) {
  if (!id || id === currentDirectoryId.value) return
  currentDirectoryId.value = id
  selected.value = null
  searchOpen.value = false
  loading.value = true
  await loadGraph(true)
}

function measure() {
  const el = stageEl.value
  if (!el) return
  const w = el.clientWidth
  const h = el.clientHeight
  if (w > 0 && h > 0) {
    size.w = w
    size.h = h
  }
}

function relayout() {
  if (!graph.value.nodes.length) return
  ensurePositions(true)
  fittedOnce = false
  alpha = 1
  startSim()
  showToast('已重新布局')
}

// ------------------------------------------------------------ 抽取 / 上传 / 清空
async function runExtract() {
  if (extracting.value) return
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读：系统图谱仅管理员可修改，共享图谱仅创建者可修改', 'err')
    return
  }
  extracting.value = true
  const dirLabel = currentDirName.value || '当前目录'
  try {
    const r = await extractGraphAsync(extractSource.value || null, currentDirectoryId.value || null)
    const job = r.data.job || {}
    if (job.id) addLocalJob(job)
    await refreshJobs()
    showToast(`已提交后台抽取任务（${dirLabel}），可继续操作或切换页面`)
  } catch (e) {
    showToast('提交抽取任务失败：' + errMsg(e), 'err')
  } finally {
    extracting.value = false
  }
}

function triggerUpload() {
  if (uploading.value || extracting.value) return
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读：请选择自己的私有图谱或由管理员操作系统图谱', 'err')
    return
  }
  uploadInput.value?.click()
}

// 选择文件后快速提交到后台队列（上传文件后立即返回，解析/向量化/抽取在后台线程执行）
async function onUploadFilesSelected(event) {
  const files = [...(event.target.files || [])]
  event.target.value = ''
  if (!files.length) return
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读：请选择自己的私有图谱或由管理员操作系统图谱', 'err')
    return
  }
  uploading.value = true
  let submitted = 0
  const failed = []
  try {
    for (let i = 0; i < files.length; i++) {
      const file = files[i]
      uploadStatus.value = `正在提交后台解析任务（${i + 1}/${files.length}）：${file.name}`
      try {
        const r = await uploadGraphFileAsync(file, currentDirectoryId.value || null, true)
        const job = r.data.job || {}
        if (job.id) addLocalJob(job)
        submitted += 1
      } catch (e) {
        failed.push({ name: file.name, error: errMsg(e) })
      }
    }
  } finally {
    uploading.value = false
    uploadStatus.value = ''
  }
  if (!submitted) {
    const first = failed[0]
    showToast(`上传抽取失败：${first ? `${first.name}（${first.error}）` : '请检查文件'}`, 'err')
    return
  }
  await refreshJobs()
  const dirLabel = currentDirName.value || '当前目录'
  const summary = `已提交 ${submitted} 个后台解析/抽取任务到「${dirLabel}」，解析完成后自动刷新图谱；可继续操作或上传下一批`
  if (failed.length) {
    showToast(`${summary}；${failed.length} 个提交失败：${failed[0].name}（${failed[0].error}）`, 'err')
  } else {
    showToast(summary)
  }
}

function askClearGraph() {
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读，不能清空', 'err')
    return
  }
  if (!graph.value.nodes.length && !graph.value.edges.length) {
    showToast('当前目录已经是空的')
    return
  }
  const dirLabel = currentDirName.value || '当前目录'
  const dirId = currentDirectoryId.value
  confirmState.value = {
    text: `确定清空目录「${dirLabel}」吗？将删除其中的 ${graph.value.nodes.length} 个知识点和 ${graph.value.edges.length} 条关系，且不可恢复（其它目录不受影响）。`,
    run: async () => {
      try {
        const r = await clearGraph(dirId)
        selected.value = null
        applyGraph(r.data, true)
        showToast(`已清空目录「${dirLabel}」`)
      } catch (e) {
        showToast('清空失败：' + errMsg(e), 'err')
      }
    },
  }
}

async function shareDirectory(dir) {
  if (!dir) return
  try {
    const r = await submitGraphDirectoryShare(dir.id)
    applyGraph(r.data, false)
    showToast(`已提交「${dir.name}」的共享申请，等待管理员审核后其他用户可见`)
  } catch (e) {
    showToast('申请共享失败：' + errMsg(e), 'err')
  }
}

async function withdrawDirectoryShare(dir) {
  if (!dir) return
  try {
    const r = await withdrawGraphDirectoryShare(dir.id)
    applyGraph(r.data, false)
    showToast(dir.share_status === 'pending' ? '已撤回共享申请，图谱恢复为私有' : '已取消共享，图谱恢复为私有')
  } catch (e) {
    showToast('取消共享失败：' + errMsg(e), 'err')
  }
}

async function runConfirm() {
  const c = confirmState.value
  confirmState.value = null
  if (c && c.run) await c.run()
}

// ------------------------------------------------------------ 关键词搜索
function highlightSegments(text, tokens) {
  const src = String(text || '')
  if (!src || !tokens || !tokens.length) return [{ text: src, hit: false }]
  const lower = src.toLowerCase()
  const ranges = []
  for (const token of tokens) {
    if (!token) continue
    let idx = lower.indexOf(token)
    while (idx !== -1) {
      ranges.push([idx, idx + token.length])
      idx = lower.indexOf(token, idx + token.length)
    }
  }
  if (!ranges.length) return [{ text: src, hit: false }]
  ranges.sort((a, b) => a[0] - b[0])
  const merged = []
  for (const r of ranges) {
    const last = merged[merged.length - 1]
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1])
    else merged.push([r[0], r[1]])
  }
  const segs = []
  let cur = 0
  for (const [s, e] of merged) {
    if (s > cur) segs.push({ text: src.slice(cur, s), hit: false })
    segs.push({ text: src.slice(s, e), hit: true })
    cur = e
  }
  if (cur < src.length) segs.push({ text: src.slice(cur), hit: false })
  return segs
}

function searchSnippet(text, tokens) {
  const src = String(text || '').trim()
  if (!src) return ''
  const lower = src.toLowerCase()
  let first = -1
  for (const t of tokens || []) {
    const idx = lower.indexOf(t)
    if (idx !== -1 && (first === -1 || idx < first)) first = idx
  }
  if (first === -1) return src.length > 96 ? src.slice(0, 96) + '…' : src
  const start = Math.max(0, first - 28)
  const end = Math.min(src.length, start + 100)
  return (start > 0 ? '…' : '') + src.slice(start, end) + (end < src.length ? '…' : '')
}

function resetSearchState() {
  searchSeq++
  clearTimeout(searchTimer)
  searchResults.value = []
  searchOpen.value = false
  searching.value = false
  searchError.value = ''
}

function onSearchInput() {
  clearTimeout(searchTimer)
  if (!searchQuery.value.trim()) {
    resetSearchState()
    return
  }
  searchTimer = setTimeout(runSearch, 220)
}

function onSearchFocus() {
  if (searchQuery.value.trim()) {
    searchOpen.value = true
    runSearch()
  }
}

function onSearchScopeChange() {
  if (searchQuery.value.trim()) runSearch()
}

function runSearch() {
  clearTimeout(searchTimer)
  const q = searchQuery.value.trim()
  if (!q) {
    resetSearchState()
    return
  }
  const seq = ++searchSeq
  const dirId = searchScope.value === 'current' ? currentDirectoryId.value || null : null
  searching.value = true
  searchError.value = ''
  searchOpen.value = true
  searchGraph(q, dirId)
    .then((r) => {
      if (seq !== searchSeq) return
      searchResults.value = r.data.results || []
      searching.value = false
    })
    .catch((e) => {
      if (seq !== searchSeq) return
      searching.value = false
      searchResults.value = []
      searchError.value = errMsg(e)
    })
}

function clearSearch() {
  clearTimeout(searchTimer)
  searchSeq++
  searchQuery.value = ''
  resetSearchState()
}

function centerOnNode(nodeId) {
  const p = pos[nodeId]
  if (!p) return
  const detailReserved = 330
  const availW = Math.max(220, size.w - detailReserved)
  const ns = clamp(Math.max(view.scale, 0.9), 0.3, 1.6)
  view.scale = ns
  view.tx = availW / 2 + 12 - p.x * ns
  view.ty = size.h / 2 - p.y * ns
}

async function goToResult(node) {
  searchOpen.value = false
  const targetId = node.id
  if (node.directory_id && node.directory_id !== currentDirectoryId.value) {
    currentDirectoryId.value = node.directory_id
    selected.value = null
    loading.value = true
    await loadGraph(true)
  }
  await nextTick()
  if (!nodeMap.value[targetId]) {
    showToast('未找到该知识点，可能已被删除', 'err')
    return
  }
  selected.value = { kind: 'node', id: targetId }
  centerOnNode(targetId)
}

// ------------------------------------------------------------ AI 图文讲解（小窗）
async function requestExplanation(nodeId, regenerate, seq) {
  explainLoading.value = true
  explainError.value = ''
  try {
    const r = await generateNodeExplanation(nodeId, regenerate)
    if (seq !== explainSeq) return
    explain.value = r.data
    explainLoading.value = false
  } catch (e) {
    if (seq !== explainSeq) return
    explainLoading.value = false
    explainError.value = errMsg(e)
  }
}

async function loadExplanation(nodeId) {
  const seq = ++explainSeq
  explain.value = null
  explainError.value = ''
  explainLoading.value = true
  try {
    const r = await getNodeExplanation(nodeId)
    if (seq !== explainSeq) return
    if (r.data.status === 'ready' && r.data.explanation) {
      explain.value = r.data
      explainLoading.value = false
      return
    }
    // 尚未生成，或知识点内容/关系已变化导致旧讲解过期：自动生成一份新的
    await requestExplanation(nodeId, false, seq)
  } catch (e) {
    if (seq !== explainSeq) return
    explainLoading.value = false
    explainError.value = errMsg(e)
  }
}

async function regenerateExplanation() {
  const node = selectedNode.value
  if (!node || explainLoading.value) return
  const seq = ++explainSeq
  explain.value = null
  await requestExplanation(node.id, true, seq)
}

async function retryExplanation() {
  const node = selectedNode.value
  if (!node || explainLoading.value) return
  const seq = ++explainSeq
  await requestExplanation(node.id, true, seq)
}

// 选中知识点的内容、所属目录或关联关系发生变化时，自动重新获取/生成对应的图文讲解
const selectedExplainSignature = computed(() => {
  const n = selectedNode.value
  if (!n) return ''
  const rels = graph.value.edges
    .filter((e) => e.source_id === n.id || e.target_id === n.id)
    .map((e) => `${e.source_id}|${e.target_id}|${e.relation}`)
    .sort()
    .join(';')
  return [n.id, n.name, n.description || '', n.category || '', n.directory_id, rels].join('||')
})

watch(selectedExplainSignature, (sig) => {
  if (!sig) {
    explainSeq++
    explain.value = null
    explainLoading.value = false
    explainError.value = ''
    return
  }
  if (selectedNode.value) loadExplanation(selectedNode.value.id)
})

// ------------------------------------------------------------ 表单：新增 / 编辑
const modalTitle = computed(() => {
  const m = modal.value
  if (!m) return ''
  if (m.type === 'directory') return m.mode === 'create' ? '新建分类目录' : '重命名目录'
  if (m.type === 'node') return m.mode === 'create' ? '添加知识点' : '编辑知识点'
  return m.mode === 'create' ? '添加关系' : '编辑关系'
})

function openCreateNode() {
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读，不能添加知识点', 'err')
    return
  }
  modal.value = {
    type: 'node',
    mode: 'create',
    data: { name: '', category: '概念', directory_id: currentDirectoryId.value, description: '' },
    error: '',
    saving: false,
  }
}

function openEditNode(node) {
  modal.value = {
    type: 'node',
    mode: 'edit',
    id: node.id,
    data: {
      name: node.name || '',
      category: node.category || '概念',
      directory_id: node.directory_id || currentDirectoryId.value,
      description: node.description || '',
    },
    error: '',
    saving: false,
  }
}

function openCreateDir() {
  modal.value = {
    type: 'directory',
    mode: 'create',
    data: { name: '' },
    error: '',
    saving: false,
  }
}

function openRenameDir(dir) {
  modal.value = {
    type: 'directory',
    mode: 'rename',
    id: dir.id,
    data: { name: dir.name || '' },
    error: '',
    saving: false,
  }
}

function askDeleteDir(dir) {
  if (directories.value.length <= 1) {
    showToast('至少需要保留一个分类目录', 'err')
    return
  }
  if (dir.node_count > 0 || dir.edge_count > 0) {
    confirmState.value = {
      text: `确定删除目录「${dir.name}」吗？该目录下的 ${dir.node_count} 个知识点和 ${dir.edge_count} 条关系将一并删除，且不可恢复（其它目录不受影响）。`,
      run: async () => {
        await doDeleteDirectory(dir, true)
      },
    }
  } else {
    doDeleteDirectory(dir, false)
  }
}

async function doDeleteDirectory(dir, cascade) {
  try {
    const r = await deleteDirectory(dir.id, cascade)
    if (Array.isArray(r.data.directories)) directories.value = r.data.directories
    if (currentDirectoryId.value === dir.id) {
      currentDirectoryId.value = r.data.fallback_directory_id || directories.value[0]?.id || ''
      selected.value = null
      loading.value = true
      await loadGraph(true)
    } else if (searchOpen.value && searchQuery.value.trim()) {
      runSearch()
    }
    showToast(`已删除目录「${dir.name}」`)
  } catch (e) {
    showToast('删除目录失败：' + errMsg(e), 'err')
  }
}

function openCreateEdge(prefillFrom = '') {
  if (!canEditCurrent.value) {
    showToast('当前图谱为只读，不能添加关系', 'err')
    return
  }
  if (graph.value.nodes.length < 2) {
    showToast('至少需要两个知识点才能建立关系', 'err')
    return
  }
  modal.value = {
    type: 'edge',
    mode: 'create',
    data: { source_id: prefillFrom, target_id: '', relation: '包含' },
    error: '',
    saving: false,
  }
}

function openEditEdge(edge) {
  modal.value = {
    type: 'edge',
    mode: 'edit',
    id: edge.id,
    data: { source_id: edge.source_id, target_id: edge.target_id, relation: edge.relation || '' },
    error: '',
    saving: false,
  }
}

async function submitModal() {
  const m = modal.value
  if (!m || m.saving) return
  m.error = ''

  if (m.type === 'directory') {
    const name = (m.data.name || '').trim()
    if (!name) {
      m.error = '请输入目录名称'
      return
    }
    m.saving = true
    try {
      if (m.mode === 'create') {
        const r = await createDirectory(name)
        modal.value = null
        selected.value = null
        applyGraph(r.data, true)
        showToast(`已新建目录「${name}」`)
      } else {
        const r = await renameDirectory(m.id, name)
        modal.value = null
        if (Array.isArray(r.data.directories)) directories.value = r.data.directories
        showToast('已重命名目录')
      }
    } catch (e) {
      m.error = errMsg(e)
      m.saving = false
    }
    return
  }

  if (m.type === 'node') {
    const name = (m.data.name || '').trim()
    if (!name) {
      m.error = '请输入知识点名称'
      return
    }
    const payload = {
      name,
      category: (m.data.category || '').trim() || '概念',
      description: (m.data.description || '').trim(),
      directory_id: m.data.directory_id || currentDirectoryId.value,
    }
    m.saving = true
    const prevDir = currentDirectoryId.value
    try {
      const r = m.mode === 'create' ? await createNode(payload) : await updateNode(m.id, payload)
      modal.value = null
      const moved = m.mode === 'edit' && !!r.data.directory_id && r.data.directory_id !== prevDir
      applyGraph(r.data, moved)
      if (r.data.node && (m.mode === 'create' || moved)) selected.value = { kind: 'node', id: r.data.node.id }
      if (m.mode === 'create') {
        showToast(`已添加知识点到「${dirName(r.data.node?.directory_id || currentDirectoryId.value)}」`)
      } else if (moved) {
        const n = r.data.removed_edges || 0
        showToast(n > 0 ? `已移动到「${dirName(r.data.directory_id)}」，原有 ${n} 条关系因目录独立已移除` : `已移动到「${dirName(r.data.directory_id)}」`)
      } else {
        showToast('已保存修改')
      }
    } catch (e) {
      m.error = errMsg(e)
      m.saving = false
    }
  } else {
    const { source_id, target_id } = m.data
    const relation = (m.data.relation || '').trim()
    if (!source_id || !target_id) {
      m.error = '请选择关系的起点和终点'
      return
    }
    if (source_id === target_id) {
      m.error = '起点和终点不能是同一个知识点'
      return
    }
    if (!relation) {
      m.error = '请输入关系名称'
      return
    }
    m.saving = true
    try {
      const r = m.mode === 'create'
        ? await createEdge({ source_id, target_id, relation })
        : await updateEdge(m.id, { source_id, target_id, relation })
      modal.value = null
      applyGraph(r.data, false)
      if (m.mode === 'create' && r.data.edge) selected.value = { kind: 'edge', id: r.data.edge.id }
      showToast(m.mode === 'create' ? '已添加关系' : '已保存修改')
    } catch (e) {
      m.error = errMsg(e)
      m.saving = false
    }
  }
}

// ------------------------------------------------------------ 删除
function confirmDeleteSelected() {
  const sel = selected.value
  if (!sel) return
  if (sel.kind === 'node') {
    const node = nodeMap.value[sel.id]
    if (!node) return
    confirmState.value = {
      text: `确定删除知识点「${node.name}」吗？与之相连的所有关系也会一并删除。`,
      run: async () => {
        try {
          const r = await deleteNode(node.id)
          selected.value = null
          applyGraph(r.data, false)
          showToast('已删除知识点')
        } catch (e) {
          showToast('删除失败：' + errMsg(e), 'err')
        }
      },
    }
  } else {
    const edge = graph.value.edges.find((e) => e.id === sel.id)
    if (!edge) return
    confirmState.value = {
      text: `确定删除关系「${nodeName(edge.source_id)} —${edge.relation}→ ${nodeName(edge.target_id)}」吗？`,
      run: async () => {
        try {
          const r = await deleteEdge(edge.id)
          selected.value = null
          applyGraph(r.data, false)
          showToast('已删除关系')
        } catch (e) {
          showToast('删除失败：' + errMsg(e), 'err')
        }
      },
    }
  }
}

async function removeEdge(edgeId) {
  try {
    const r = await deleteEdge(edgeId)
    applyGraph(r.data, false)
    showToast('已删除关系')
  } catch (e) {
    showToast('删除失败：' + errMsg(e), 'err')
  }
}

function askAbout(node) {
  emit('ask', `请结合课程资料解释知识点「${node.name}」的含义，并说明它与其他相关知识点的关系。`)
}

// ------------------------------------------------------------ 后台任务完成后刷新图谱
const knownGraphJobStatus = new Map()

async function refreshAfterGraphJobs(jobs) {
  let needReload = false
  for (const job of jobs) {
    if (job.kind !== 'graph_upload' && job.kind !== 'graph_extract') continue
    const prev = knownGraphJobStatus.get(job.id)
    knownGraphJobStatus.set(job.id, job.status)
    if (!prev) continue // 首次见到的任务（历史终态或挂载前已在跑）不在本页重复提示；初次加载会刷新数据
    if (prev === job.status || isJobActive(job)) continue
    if (job.status === 'succeeded') {
      needReload = true
      const r = job.result || {}
      let detail = ''
      if (r.created_nodes !== undefined) {
        detail = `：新增 ${r.created_nodes} 个知识点、${r.created_edges || 0} 条关系`
        if (r.duplicate_nodes) detail += `，跳过 ${r.duplicate_nodes} 个已有知识点`
        if (r.mode) detail += `（${r.mode === 'llm' ? 'AI 识别' : '规则抽取'}）`
      }
      showToast(`后台${job.kind === 'graph_upload' ? '资料解析' : '图谱抽取'}完成「${job.title}」${detail}`)
    } else if (job.status === 'failed') {
      showToast(`后台任务失败「${job.title}」：${job.error || '请重试'}`, 'err')
    }
  }
  if (needReload) await loadGraph(false)
}

watch(() => jobState.jobs, (jobs) => { refreshAfterGraphJobs(jobs) }, { deep: true, immediate: true })

// ------------------------------------------------------------ 生命周期
onMounted(async () => {
  await nextTick()
  measure()
  if (typeof ResizeObserver !== 'undefined' && stageEl.value) {
    resizeObserver = new ResizeObserver(() => {
      measure()
    })
    resizeObserver.observe(stageEl.value)
  }
  loadGraph(false)
})

onBeforeUnmount(() => {
  stopSim()
  if (resizeObserver) resizeObserver.disconnect()
  clearTimeout(toastTimer)
})
</script>

<template>
  <div class="graph-view">
    <div class="g-toolbar">
      <div class="g-head">
        <strong>知识图谱</strong>
        <span v-if="currentDirName" class="g-curdir" title="当前选中的分类目录">{{ currentDirName }}</span>
        <span class="g-count">{{ graph.nodes.length }} 个知识点 · {{ graph.edges.length }} 条关系</span>
      </div>
      <div class="g-actions">
        <input
          ref="uploadInput" class="graph-upload-input" type="file" multiple
          accept=".pdf,.docx,.pptx,.txt,.md,.markdown" @change="onUploadFilesSelected"
        />
        <button
          class="btn upload-btn" :disabled="uploading || extracting || !canEditCurrent"
          title="上传 PDF / Word(.docx) / PPT(.pptx) / TXT / MD：后台解析并抽取知识点，提交后可继续操作或选择下一批（只读图谱不可用）"
          @click="triggerUpload"
        >{{ uploading ? '正在提交…' : '↑ 上传资料' }}</button>
        <div class="extract-group">
          <select v-model="extractSource" :disabled="extracting || uploading || !documents.length || !canEditCurrent" title="选择抽取范围">
            <option value="">全部资料</option>
            <option v-for="d in documents" :key="d.source" :value="d.source">{{ d.source }}（{{ d.chunks }} 段）</option>
          </select>
          <button class="btn primary" :disabled="extracting || uploading || !documents.length || !canEditCurrent" title="抽取并合并到当前目录" @click="runExtract">
            {{ extracting ? '提交中…' : '从资料抽取' }}
          </button>
        </div>
        <button class="btn" title="添加到当前目录" :disabled="!canEditCurrent" @click="openCreateNode">＋ 知识点</button>
        <button class="btn" title="连接当前目录内的两个知识点" :disabled="!canEditCurrent || graph.nodes.length < 2" @click="openCreateEdge()">＋ 关系</button>
        <button class="btn" :disabled="!graph.nodes.length" @click="relayout">重新布局</button>
        <button class="btn danger-ghost" title="清空当前目录" :disabled="!canEditCurrent || (!graph.nodes.length && !graph.edges.length)" @click="askClearGraph">清空</button>
      </div>
    </div>

    <div v-if="graphJobs.length" class="async-job-panel">
      <div class="async-job-panel-head"><strong>后台任务</strong><span>解析与抽取在后台进行，可继续操作或上传下一批</span></div>
      <div v-for="job in graphJobs" :key="job.id" class="async-job-row" :class="job.status">
        <span class="async-job-status">{{ job.status_label }}</span>
        <span class="async-job-title" :title="job.title">{{ job.title }}</span>
        <span class="async-job-msg">{{ job.status === 'failed' ? job.error : job.message }}</span>
        <span v-if="isJobActive(job)" class="async-job-pct">{{ job.progress }}%</span>
      </div>
    </div>

    <div v-if="currentDirInfo && !canEditCurrent" class="readonly-hint">
      🔒 只读图谱：{{ currentDirInfo.kind_label }}。{{ currentDirInfo.is_system ? '系统图谱仅管理员可修改' : '共享图谱仅创建者可修改' }}；你可以浏览、搜索、查看 AI 讲解或用它组卷。每个用户都可以在左侧新建自己的私有图谱目录。
    </div>

    <div v-if="!documents.length" class="doc-hint">
      还没有课程资料：可直接点击上方「↑ 上传资料」上传 PDF / Word(.docx) / PPT(.pptx) / TXT / MD，系统会提取主要知识点并合并到当前目录；也可以先到「对话」页上传资料后回来抽取，或手动添加知识点。旧版 .doc / .ppt 请先另存为 .docx / .pptx。
    </div>

    <div class="g-main">
      <!-- 分类目录侧栏 -->
      <aside class="dir-sidebar">
        <div class="dir-head">
          <span class="dir-title">分类目录</span>
          <button class="dir-add" title="新建分类目录" @click="openCreateDir">＋</button>
        </div>
        <ul class="dir-list">
          <li
            v-for="d in directories"
            :key="d.id"
            class="dir-item"
            :class="{ active: d.id === currentDirectoryId }"
            :title="`${d.node_count} 个知识点 · ${d.edge_count} 条关系`"
            @click="switchDirectory(d.id)"
          >
            <svg class="dir-ico" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
            <span class="dir-name" :title="d.kind_label">{{ d.name }}</span>
            <span class="dir-kind" :class="'k-' + d.kind">{{ d.kind_label }}</span>
            <span class="dir-count">{{ d.node_count }}</span>
            <span class="dir-actions">
              <button
                v-if="d.is_owner && !d.is_system" class="share-act"
                :title="d.share_status === 'pending' ? '撤回共享申请' : d.share_status === 'approved' ? '取消共享（恢复私有）' : d.share_status === 'rejected' ? '重新申请共享' : '申请共享（需管理员审核）'"
                @click.stop="(d.share_status === 'pending' || d.share_status === 'approved') ? withdrawDirectoryShare(d) : shareDirectory(d)"
              >{{ d.share_status === 'pending' || d.share_status === 'approved' ? '↩' : '↗' }}</button>
              <button v-if="d.can_edit" title="重命名目录" @click.stop="openRenameDir(d)">✎</button>
              <button v-if="d.can_edit" title="删除目录" @click.stop="askDeleteDir(d)">×</button>
            </span>
          </li>
        </ul>
        <div class="dir-foot">系统图谱所有人可见、仅管理员可修改；用户新建目录为自己的私有图谱，点击目录上的 ↗ 可申请共享，管理员审核通过后其他用户只读可见。各目录知识点与关系相互独立。</div>
      </aside>

      <div
        ref="stageEl"
        class="stage-wrap"
        @wheel.prevent="onWheel"
        @pointerdown="onStageDown"
        @pointermove="onStageMove"
        @pointerup="onStageUp"
        @pointercancel="onStageUp"
      >
        <!-- 关键词搜索 -->
        <div class="search-box" @pointerdown.stop @wheel.stop>
          <div class="search-row">
            <svg class="search-ico" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
            <input
              v-model="searchQuery"
              class="search-input"
              type="text"
              placeholder="搜索知识点关键词…"
              autocomplete="off"
              @input="onSearchInput"
              @focus="onSearchFocus"
              @keydown.enter.prevent="runSearch"
              @keydown.esc="searchOpen = false"
            />
            <select v-model="searchScope" class="search-scope" title="搜索范围" @change="onSearchScopeChange">
              <option value="current">当前目录</option>
              <option value="global">全局</option>
            </select>
            <button v-if="searchQuery" class="search-clear" title="清除搜索" @click="clearSearch">×</button>
          </div>
          <div v-if="searchOpen" class="search-panel">
            <div class="sr-head">
              <template v-if="searching">搜索中…</template>
              <template v-else>
                找到 <b>{{ searchResults.length }}</b> 个知识点
                <span class="sr-scope">· {{ searchScope === 'global' ? '全局搜索（所有目录）' : `仅当前目录「${currentDirName}」` }}</span>
              </template>
            </div>
            <div v-if="searchError" class="sr-error">{{ searchError }}</div>
            <ul v-else-if="!searching" class="sr-list">
              <li v-for="r in searchResults" :key="r.id" class="sr-item" @click="goToResult(r)">
                <div class="sr-title">
                  <template v-for="(seg, i) in highlightSegments(r.name, searchTokens)" :key="i">
                    <mark v-if="seg.hit">{{ seg.text }}</mark><template v-else>{{ seg.text }}</template>
                  </template>
                </div>
                <div class="sr-sub">
                  <span class="sr-dir" :class="{ other: r.directory_id !== currentDirectoryId }">{{ r.directory_name }}</span>
                  <span class="sr-type">{{ r.category || '概念' }}</span>
                </div>
                <div v-if="r.description" class="sr-desc">
                  <template v-for="(seg, i) in highlightSegments(searchSnippet(r.description, searchTokens), searchTokens)" :key="i">
                    <mark v-if="seg.hit">{{ seg.text }}</mark><template v-else>{{ seg.text }}</template>
                  </template>
                </div>
                <div v-else class="sr-desc empty">暂无描述</div>
              </li>
              <li v-if="!searchResults.length" class="sr-empty">
                没有找到匹配的知识点<template v-if="searchScope === 'global'">（已搜索全部目录）</template><template v-else>（当前仅搜索「{{ currentDirName }}」）</template>
                <div class="sr-empty-tip">试试更换关键词，或将搜索范围切换为「全局」</div>
              </li>
            </ul>
          </div>
        </div>

        <svg class="stage" :width="size.w" :height="size.h" :viewBox="`0 0 ${size.w} ${size.h}`">
        <defs>
          <marker id="g-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#aeb7c4" />
          </marker>
          <marker id="g-arrow-sel" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#2563eb" />
          </marker>
        </defs>

        <g :transform="groupTransform">
          <!-- 关系边 -->
          <g v-for="e in renderEdges" :key="e.id" class="edge">
            <line
              class="edge-hit"
              :x1="e.geo.x1" :y1="e.geo.y1" :x2="e.geo.x2" :y2="e.geo.y2"
              @pointerdown.stop
              @click="selectEdge(e)"
            />
            <line
              class="edge-line"
              :class="{ selected: isEdgeSelected(e.id) }"
              :x1="e.geo.x1" :y1="e.geo.y1" :x2="e.geo.x2" :y2="e.geo.y2"
              :marker-end="isEdgeSelected(e.id) ? 'url(#g-arrow-sel)' : 'url(#g-arrow)'"
            />
            <text
              class="edge-label"
              :class="{ selected: isEdgeSelected(e.id) }"
              :x="e.geo.lx" :y="e.geo.ly"
              @pointerdown.stop
              @click="selectEdge(e)"
            >{{ e.relation }}</text>
          </g>

          <!-- 知识点节点 -->
          <g
            v-for="n in graph.nodes"
            :key="n.id"
            class="node"
            :class="{ selected: isNodeSelected(n.id) }"
            :transform="`translate(${pos[n.id]?.x || 0}, ${pos[n.id]?.y || 0})`"
            @pointerdown="onNodeDown($event, n)"
            @pointermove="onNodeMove"
            @pointerup="onNodeUp"
            @pointercancel="onNodeUp"
          >
            <circle class="node-halo" :r="radiusOf(n) + 6" :fill="colorFor(n.category)" />
            <circle class="node-circle" :r="radiusOf(n)" :fill="colorFor(n.category)" />
            <text class="node-label" :y="radiusOf(n) + 16">{{ n.name }}</text>
          </g>
        </g>
      </svg>

      <div v-if="loading" class="overlay-msg">加载图谱中…</div>

      <div v-else-if="!graph.nodes.length && !extracting && !uploading && !hasActiveGraphJobs" class="empty-state">
        <div class="empty-icon">◈</div>
        <h3>目录「{{ currentDirName }}」还没有知识点</h3>
        <p v-if="documents.length">点击上方「从资料抽取」，将知识点与关系抽取到当前目录；也可以点击「↑ 上传资料」直接上传文件，或点击「＋ 知识点」手动添加。</p>
        <p v-else>点击上方「↑ 上传资料」上传 PDF / Word / PPT / TXT / MD 并抽取知识点；也可以点击「＋ 知识点」手动添加，或切换左侧其它分类目录查看。</p>
      </div>

      <div v-if="extracting || uploading" class="busy">
        <span class="spinner"></span>
        <span>{{ uploading ? (uploadStatus || '正在提交后台解析任务…') : '正在提交后台抽取任务…' }}</span>
      </div>

      <div v-if="categories.length && graph.nodes.length" class="legend">
        <span v-for="c in categories" :key="c" class="legend-item">
          <i :style="{ background: colorFor(c) }"></i>{{ c }}
        </span>
      </div>

      <div v-if="graph.nodes.length" class="stage-tip">拖拽节点移动 · 拖动空白平移 · 滚轮缩放 · 点击节点/关系查看详情</div>

      <div v-if="graph.nodes.length" class="zoom-ctrls" @pointerdown.stop>
        <button title="放大" @click="zoomBy(1.2)">＋</button>
        <button title="缩小" @click="zoomBy(1 / 1.2)">－</button>
        <button title="适应窗口" @click="fitView()">⤢</button>
      </div>

      <!-- 详情面板：知识点 -->
      <aside v-if="selectedNode" class="detail-card" @pointerdown.stop @wheel.stop>
        <button class="close" title="关闭" @click="selected = null">×</button>
        <div class="d-kind">知识点</div>
        <h3>{{ selectedNode.name }}</h3>
        <span class="cat-badge" :style="{ background: colorFor(selectedNode.category) }">{{ selectedNode.category || '概念' }}</span>
        <p class="d-desc">{{ selectedNode.description || '暂无描述，可点击下方「编辑」补充。' }}</p>
        <div class="d-meta">
          <div>所属目录：{{ dirName(selectedNode.directory_id) }}</div>
          <div>
            来源：{{ selectedNode.source || '未知' }}
            <span v-if="selectedNode.created_at"> · {{ selectedNode.created_at }}</span>
          </div>
        </div>
        <!-- AI 图文讲解小窗（简约版：仅讲当前知识点，全部可见文字 ≤ 1000 字） -->
        <div class="explain-box">
          <div class="explain-head">
            <span class="explain-heading">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/><path d="M19 15l.7 1.8 1.8.7-1.8.7L19 20l-.7-1.8-1.8-.7 1.8-.7L19 15z"/></svg>
              AI 图文讲解
            </span>
            <span v-if="explainReady && explain && explain.char_count !== undefined" class="explain-count" :title="`讲解内容共 ${explain.char_count} 字，硬上限 ${explain.limit || 1000} 字`">{{ explain.char_count }} / {{ explain.limit || 1000 }} 字</span>
            <button v-if="explainReady && !explainLoading" class="explain-regen" title="重新生成简约讲解" @click="regenerateExplanation">↻ 重新生成</button>
          </div>

          <div v-if="explainLoading" class="explain-loading">
            <span class="spinner"></span>
            <div>
              <div>AI 正在生成简约图文讲解…</div>
              <div class="explain-loading-tip">单知识点范围 · 目标 350~700 字 · 硬上限 1000 字</div>
            </div>
          </div>

          <div v-else-if="explainError" class="explain-error">
            <div>生成讲解失败：{{ explainError }}</div>
            <button class="btn" @click="retryExplanation">重试</button>
          </div>

          <div v-else-if="explainReady" class="explain-window">
            <div class="explain-cover" :style="explainCoverStyle(selectedNode.category)">
              <div class="cover-art" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="42" height="42" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path :d="explainIconPath(explain.explanation.sections[0]?.icon)" /></svg>
              </div>
              <div class="cover-text">
                <div class="cover-eyebrow">知识图文 · {{ dirName(selectedNode.directory_id) }}</div>
                <div class="cover-title">{{ explain.explanation.title }}</div>
                <div v-if="explain.explanation.subtitle" class="cover-sub">{{ explain.explanation.subtitle }}</div>
                <div v-if="explain.explanation.keywords && explain.explanation.keywords.length" class="cover-keywords">
                  <span v-for="(kw, i) in explain.explanation.keywords" :key="i">#{{ kw }}</span>
                </div>
              </div>
            </div>
            <div class="explain-sections">
              <div v-for="(sec, i) in explain.explanation.sections" :key="i" class="explain-section">
                <span class="ex-ico" :class="'ico-' + (sec.icon || 'idea')">
                  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="explainIconPath(sec.icon)" /></svg>
                </span>
                <div class="ex-body">
                  <div class="ex-heading">{{ sec.heading }}</div>
                  <div class="ex-text">{{ sec.text }}</div>
                </div>
              </div>
            </div>
            <div v-if="explain.explanation.takeaway" class="explain-takeaway">
              <span class="takeaway-star">✦</span>
              <span>{{ explain.explanation.takeaway }}</span>
            </div>
            <div class="explain-foot">
              <span class="explain-mode" :class="{ llm: explain.mode === 'llm' }">{{ explainModeLabel }}</span>
              <span>仅讲解当前知识点 · 内容上限 1000 字</span>
            </div>
          </div>

          <div v-else class="explain-empty">
            <p>为「{{ selectedNode.name }}」生成一张简约的图文讲解卡。</p>
            <button class="btn primary" @click="retryExplanation">生成图文讲解</button>
          </div>
        </div>

        <div class="d-section-title">关联关系（{{ selectedNodeEdges.length }}）</div>
        <ul class="rel-list">
          <li v-for="item in selectedNodeEdges" :key="item.id">
            <template v-if="item.outgoing">
              <span class="rel-tag">{{ item.relation }}</span>
              <span class="rel-arrow">→</span>
              <a @click="focusNode(item.other.id)">{{ item.other.name }}</a>
            </template>
            <template v-else>
              <a @click="focusNode(item.other.id)">{{ item.other.name }}</a>
              <span class="rel-tag">{{ item.relation }}</span>
              <span class="rel-arrow">→</span>
              <span class="rel-self">本知识点</span>
            </template>
            <button v-if="canEditCurrent" class="mini-del" title="删除该关系" @click="removeEdge(item.id)">×</button>
          </li>
          <li v-if="!selectedNodeEdges.length" class="rel-empty">暂无关联关系，可点击「＋ 关系」连接其他知识点。</li>
        </ul>
        <div class="d-actions">
          <button class="btn primary" @click="askAbout(selectedNode)">向 AI 提问</button>
          <template v-if="canEditCurrent">
            <button class="btn" @click="openEditNode(selectedNode)">编辑</button>
            <button class="btn danger" @click="confirmDeleteSelected">删除</button>
          </template>
        </div>
      </aside>

      <!-- 详情面板：关系 -->
      <aside v-else-if="selectedEdge" class="detail-card" @pointerdown.stop @wheel.stop>
        <button class="close" title="关闭" @click="selected = null">×</button>
        <div class="d-kind">关系</div>
        <h3>{{ selectedEdge.relation }}</h3>
        <div class="edge-endpoints">
          <a class="ep-node" @click="focusNode(selectedEdge.source_id)">{{ nodeName(selectedEdge.source_id) }}</a>
          <div class="ep-arrow">── {{ selectedEdge.relation }} ──▶</div>
          <a class="ep-node" @click="focusNode(selectedEdge.target_id)">{{ nodeName(selectedEdge.target_id) }}</a>
        </div>
        <p class="d-desc">箭头表示关系方向：起点是主体，终点是客体。</p>
        <div v-if="canEditCurrent" class="d-actions">
          <button class="btn" @click="openEditEdge(selectedEdge)">编辑关系</button>
          <button class="btn danger" @click="confirmDeleteSelected">删除关系</button>
        </div>
      </aside>

      <div class="toast-wrap" @pointerdown.stop>
        <transition name="toast">
          <div v-if="toast.show" class="toast" :class="toast.kind">{{ toast.text }}</div>
        </transition>
      </div>
      </div>
    </div>

    <!-- 新增 / 编辑弹窗 -->
    <div v-if="modal" class="overlay" @click.self="modal = null" @pointerdown.stop @wheel.stop>
      <div class="modal">
        <h3>{{ modalTitle }}</h3>

        <template v-if="modal.type === 'node'">
          <label class="field">名称
            <input v-model="modal.data.name" maxlength="24" placeholder="例如：卷积神经网络" @keydown.enter.prevent="submitModal" />
          </label>
          <label class="field">所属目录
            <select v-model="modal.data.directory_id">
              <option v-for="d in directories.filter((x) => x.can_edit)" :key="d.id" :value="d.id">{{ d.name }}{{ d.id === currentDirectoryId ? '（当前目录）' : '' }}</option>
            </select>
          </label>
          <label class="field">类型（用于节点颜色标签）
            <input v-model="modal.data.category" list="g-cat-list" maxlength="16" placeholder="概念" />
            <datalist id="g-cat-list"><option v-for="c in CATEGORIES" :key="c" :value="c" /></datalist>
          </label>
          <label class="field">描述
            <textarea v-model="modal.data.description" rows="3" maxlength="400" placeholder="一句话解释该知识点（可选）"></textarea>
          </label>
          <p v-if="modal.mode === 'edit' && modal.data.directory_id !== currentDirectoryId" class="form-hint warn">更换所属目录后，该知识点原有的关联关系将被移除（不同目录的知识点相互独立）。</p>
        </template>

        <template v-else-if="modal.type === 'edge'">
          <label class="field">起点（主体）
            <select v-model="modal.data.source_id">
              <option value="" disabled>请选择知识点</option>
              <option v-for="n in graph.nodes" :key="n.id" :value="n.id">{{ n.name }}</option>
            </select>
          </label>
          <label class="field">关系
            <input v-model="modal.data.relation" list="g-rel-list" maxlength="20" placeholder="如：包含 / 属于 / 基于" @keydown.enter.prevent="submitModal" />
            <datalist id="g-rel-list"><option v-for="r in RELATIONS" :key="r" :value="r" /></datalist>
          </label>
          <label class="field">终点（客体）
            <select v-model="modal.data.target_id">
              <option value="" disabled>请选择知识点</option>
              <option v-for="n in graph.nodes" :key="n.id" :value="n.id">{{ n.name }}</option>
            </select>
          </label>
          <p class="form-hint">仅可连接当前目录「{{ currentDirName }}」内的知识点，不同目录相互独立。方向：起点 ── 关系 ──▶ 终点，例如「深度学习」属于「机器学习」。</p>
        </template>

        <template v-else>
          <label class="field">目录名称
            <input v-model="modal.data.name" maxlength="24" placeholder="例如：第一章 图像处理" @keydown.enter.prevent="submitModal" />
          </label>
          <p class="form-hint">每个分类目录拥有独立的知识点与关系，可随时重命名或删除。</p>
        </template>

        <p v-if="modal.error" class="form-error">{{ modal.error }}</p>
        <div class="modal-actions">
          <button class="btn" @click="modal = null">取消</button>
          <button class="btn primary" :disabled="modal.saving" @click="submitModal">{{ modal.saving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>

    <!-- 删除确认 -->
    <div v-if="confirmState" class="overlay" @click.self="confirmState = null" @pointerdown.stop @wheel.stop>
      <div class="modal small">
        <h3>请确认</h3>
        <p class="confirm-text">{{ confirmState.text }}</p>
        <div class="modal-actions">
          <button class="btn" @click="confirmState = null">取消</button>
          <button class="btn danger-solid" @click="runConfirm">确定删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.graph-view {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  position: relative;
  background: #f7f8fa;
}

/* 工具栏 */
.g-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 16px;
  background: #fff;
  border-bottom: 1px solid #e6e8eb;
}
.g-head { display: flex; align-items: baseline; gap: 10px; }
.g-head strong { font-size: 15px; }
.g-count { font-size: 12px; color: #8a93a0; }
.g-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.graph-upload-input { display: none; }
.btn.upload-btn { background: linear-gradient(135deg, #14b8a6, #0d9488); border-color: transparent; color: #fff; font-weight: 600; }
.btn.upload-btn:hover:not(:disabled) { background: linear-gradient(135deg, #0d9488, #0f766e); }
.extract-group { display: flex; align-items: center; gap: 6px; }
.extract-group select {
  height: 32px;
  max-width: 220px;
  padding: 0 8px;
  border: 1px solid #dbe0e7;
  border-radius: 8px;
  background: #fafbfc;
  font-size: 12px;
  color: #334155;
  outline: none;
}
.extract-group select:disabled { opacity: 0.55; }

.btn {
  height: 32px;
  padding: 0 12px;
  border: 1px solid #dbe0e7;
  background: #fff;
  color: #334155;
  border-radius: 8px;
  font-size: 12.5px;
  cursor: pointer;
  white-space: nowrap;
  font-family: inherit;
  transition: background 0.15s, border-color 0.15s;
}
.btn:hover:not(:disabled) { background: #f1f5f9; border-color: #cbd5e1; }
.btn:disabled { opacity: 0.45; cursor: not-allowed; }
.btn.primary { background: linear-gradient(135deg, #3b82f6, #2563eb); border-color: transparent; color: #fff; }
.btn.primary:hover:not(:disabled) { background: linear-gradient(135deg, #2f74ec, #1d4ed8); }
.btn.danger { color: #dc2626; border-color: #fecaca; background: #fff5f5; }
.btn.danger:hover:not(:disabled) { background: #fee2e2; }
.btn.danger-ghost { color: #b91c1c; }
.btn.danger-solid { background: #dc2626; border-color: transparent; color: #fff; }
.btn.danger-solid:hover:not(:disabled) { background: #b91c1c; }

.doc-hint {
  padding: 7px 16px;
  font-size: 12px;
  color: #8a6d1f;
  background: #fffbeb;
  border-bottom: 1px solid #fde68a;
}

.g-curdir {
  font-size: 12px;
  color: #2563eb;
  background: #eff6ff;
  border: 1px solid #dbeafe;
  padding: 2px 9px;
  border-radius: 999px;
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 分类目录侧栏 */
.readonly-hint { margin: 0 12px 8px; padding: 8px 12px; font-size: 12px; line-height: 1.65; color: #475569; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; }
.g-main { flex: 1; min-height: 0; display: flex; }
.dir-sidebar {
  width: 242px;
  flex: none;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
  border-right: 1px solid #e6e8eb;
}
.dir-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 12px 8px 14px;
}
.dir-title { font-size: 12px; font-weight: 700; color: #64748b; letter-spacing: 0.04em; }
.dir-add {
  width: 24px;
  height: 24px;
  padding: 0;
  display: grid;
  place-items: center;
  border: 1px solid #dbe0e7;
  border-radius: 7px;
  background: #fff;
  color: #2563eb;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}
.dir-add:hover { background: #eff6ff; border-color: #bfdbfe; }
.dir-list {
  list-style: none;
  margin: 0;
  padding: 4px 8px;
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.dir-item {
  display: flex;
  align-items: center;
  gap: 7px;
  min-height: 36px;
  padding: 8px 8px 8px 9px;
  border-radius: 9px;
  border: 1px solid transparent;
  font-size: 13px;
  color: #475569;
  cursor: pointer;
  transition: background 0.15s;
}
.dir-item:hover { background: #f8fafc; }
.dir-item.active { background: #eff6ff; color: #1d4ed8; font-weight: 600; border-color: #dbeafe; }
.dir-ico { flex: none; color: #94a3b8; }
.dir-item.active .dir-ico { color: #2563eb; }
.dir-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dir-kind { flex: none; font-size: 9.5px; font-weight: 500; padding: 1px 5px; border-radius: 4px; white-space: nowrap; }
.dir-kind.k-system { background: #f1f5f9; color: #64748b; }
.dir-kind.k-private { background: #f0f9ff; color: #0369a1; }
.dir-kind.k-pending { background: #fffbeb; color: #b45309; }
.dir-kind.k-shared { background: #ecfdf5; color: #047857; }
.dir-kind.k-rejected { background: #fef2f2; color: #b91c1c; }
.dir-count {
  flex: none;
  min-width: 22px;
  text-align: center;
  font-size: 11px;
  font-weight: 500;
  color: #94a3b8;
  background: #f1f5f9;
  border-radius: 999px;
  padding: 1px 7px;
}
.dir-item.active .dir-count { background: #dbeafe; color: #1d4ed8; }
.dir-actions { display: none; flex: none; gap: 1px; }
.dir-item:hover .dir-actions, .dir-item.active .dir-actions { display: inline-flex; }
.dir-actions button {
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1;
  border-radius: 5px;
  cursor: pointer;
}
.dir-actions button:hover { color: #1d4ed8; background: #dbeafe; }
.dir-actions button.share-act { color: #0f766e; font-weight: 700; }
.dir-actions button.share-act:hover { color: #0f766e; background: #ccfbf1; }
.dir-actions button:last-child:hover { color: #dc2626; background: #fee2e2; }
.dir-foot {
  padding: 9px 12px 11px;
  font-size: 11px;
  line-height: 1.65;
  color: #94a3b8;
  border-top: 1px solid #f1f5f9;
}

/* 关键词搜索 */
.search-box {
  position: absolute;
  top: 12px;
  left: 12px;
  width: min(420px, calc(100% - 24px));
  z-index: 4;
}
.search-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px 5px 11px;
  background: #fff;
  border: 1px solid #dbe0e7;
  border-radius: 12px;
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.08);
  transition: border-color 0.15s, box-shadow 0.15s;
}
.search-row:focus-within {
  border-color: #93c5fd;
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12), 0 4px 14px rgba(15, 23, 42, 0.08);
}
.search-ico { flex: none; color: #94a3b8; }
.search-input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  font: inherit;
  font-size: 13.5px;
  color: #1f2329;
  padding: 5px 2px;
}
.search-input::placeholder { color: #a3adb9; }
.search-scope {
  flex: none;
  height: 28px;
  padding: 0 6px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  font: inherit;
  font-size: 12px;
  color: #475569;
  outline: none;
  cursor: pointer;
}
.search-scope:focus { border-color: #93c5fd; }
.search-clear {
  flex: none;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
}
.search-clear:hover { background: #f1f5f9; color: #475569; }
.search-panel {
  margin-top: 7px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.16);
  overflow: hidden;
  cursor: default;
}
.sr-head {
  padding: 9px 13px;
  font-size: 12px;
  color: #64748b;
  background: #f8fafc;
  border-bottom: 1px solid #eef2f6;
}
.sr-head b { color: #1d4ed8; }
.sr-scope { color: #94a3b8; }
.sr-list {
  list-style: none;
  margin: 0;
  padding: 5px;
  max-height: 340px;
  overflow-y: auto;
}
.sr-item {
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 9px;
  cursor: pointer;
  transition: background 0.12s;
}
.sr-item:hover { background: #eff6ff; border-color: #dbeafe; }
.sr-title { font-size: 13.5px; font-weight: 600; color: #1f2937; line-height: 1.45; word-break: break-word; }
.sr-sub { margin-top: 3px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 11px; color: #94a3b8; }
.sr-dir { background: #f1f5f9; color: #475569; padding: 1px 7px; border-radius: 6px; }
.sr-dir.other { background: #fef3c7; color: #92400e; }
.sr-type { color: #94a3b8; }
.sr-desc { margin-top: 4px; font-size: 12px; color: #64748b; line-height: 1.6; word-break: break-word; }
.sr-desc.empty { color: #b0b8c4; font-style: italic; }
.search-panel mark { background: #fde68a; color: inherit; border-radius: 3px; padding: 0 1px; }
.sr-empty { padding: 20px 12px; text-align: center; font-size: 12.5px; color: #94a3b8; line-height: 1.7; }
.sr-empty-tip { margin-top: 4px; font-size: 11.5px; color: #b0b8c4; }
.sr-error { padding: 14px; font-size: 12.5px; color: #b91c1c; }

/* 舞台 */
.stage-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  overflow: hidden;
  cursor: grab;
  touch-action: none;
  background-color: #fbfcfd;
  background-image: radial-gradient(#dde3ea 1px, transparent 1px);
  background-size: 22px 22px;
}
.stage-wrap:active { cursor: grabbing; }
.stage { display: block; user-select: none; }

.edge-hit {
  stroke: transparent;
  stroke-width: 14;
  pointer-events: stroke;
  cursor: pointer;
}
.edge-line {
  stroke: #aeb7c4;
  stroke-width: 1.5;
  pointer-events: none;
}
.edge-line.selected { stroke: #2563eb; stroke-width: 2.6; }
.edge-label {
  font-size: 10.5px;
  fill: #75808e;
  text-anchor: middle;
  paint-order: stroke;
  stroke: #fbfcfd;
  stroke-width: 3px;
  stroke-linejoin: round;
  pointer-events: auto;
  cursor: pointer;
  user-select: none;
}
.edge-label.selected { fill: #2563eb; font-weight: 700; }

.node { cursor: grab; }
.node:active { cursor: grabbing; }
.node-halo { opacity: 0; transition: opacity 0.15s; pointer-events: none; }
.node.selected .node-halo { opacity: 0.22; }
.node-circle {
  stroke: #fff;
  stroke-width: 2;
  filter: drop-shadow(0 2px 3px rgba(15, 23, 42, 0.18));
}
.node.selected .node-circle { stroke: #1e3a8a; stroke-width: 2.5; }
.node-label {
  font-size: 12px;
  fill: #334155;
  text-anchor: middle;
  paint-order: stroke;
  stroke: #fbfcfd;
  stroke-width: 3px;
  stroke-linejoin: round;
  pointer-events: auto;
  cursor: grab;
  user-select: none;
}
.node.selected .node-label { fill: #1d4ed8; font-weight: 700; }

/* 叠加层 */
.overlay-msg, .empty-state, .busy {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  background: rgba(250, 251, 252, 0.88);
  color: #64748b;
  font-size: 13px;
}
.empty-state { pointer-events: none; padding: 24px; text-align: center; }
.empty-icon { font-size: 40px; color: #cbd5e1; line-height: 1; margin-bottom: 10px; }
.empty-state h3 { margin: 0 0 8px; font-size: 16px; color: #475569; }
.empty-state p { margin: 0; max-width: 460px; line-height: 1.7; font-size: 13px; }

.busy {
  flex-direction: row;
  gap: 10px;
  background: rgba(255, 255, 255, 0.82);
  font-size: 13.5px;
  color: #334155;
  z-index: 3;
}
.spinner {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 2.5px solid #dbeafe;
  border-top-color: #2563eb;
  animation: spin 0.8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

.legend {
  position: absolute;
  left: 12px;
  bottom: 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid #e6e8eb;
  padding: 6px 10px;
  border-radius: 10px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
  font-size: 11.5px;
  color: #475569;
  pointer-events: none;
}
.legend-item { display: inline-flex; align-items: center; gap: 5px; }
.legend-item i { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }

.stage-tip {
  position: absolute;
  left: 50%;
  bottom: 12px;
  transform: translateX(-55%);
  font-size: 11px;
  color: #94a3b8;
  white-space: nowrap;
  pointer-events: none;
  user-select: none;
}

.zoom-ctrls {
  position: absolute;
  right: 12px;
  bottom: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 4px;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
}
.zoom-ctrls button {
  width: 30px;
  height: 28px;
  border: 0;
  background: transparent;
  border-radius: 6px;
  cursor: pointer;
  font-size: 15px;
  color: #475569;
  line-height: 1;
}
.zoom-ctrls button:hover { background: #f1f5f9; color: #1d4ed8; }

/* 详情卡片 */
.detail-card {
  position: absolute;
  top: 12px;
  right: 12px;
  width: 324px;
  max-height: calc(100% - 24px);
  overflow-y: auto;
  background: #fff;
  border: 1px solid #e6e8eb;
  border-radius: 14px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12);
  padding: 16px;
  cursor: default;
  z-index: 2;
}
.detail-card .close {
  position: absolute;
  right: 10px;
  top: 8px;
  border: 0;
  background: transparent;
  font-size: 18px;
  color: #94a3b8;
  cursor: pointer;
  line-height: 1;
  padding: 2px 6px;
}
.detail-card .close:hover { color: #334155; }
.d-kind { font-size: 11px; color: #94a3b8; letter-spacing: 0.08em; margin-bottom: 4px; }
.detail-card h3 { margin: 0 0 8px; font-size: 17px; padding-right: 22px; line-height: 1.4; word-break: break-word; }
.cat-badge {
  display: inline-block;
  font-size: 11px;
  color: #fff;
  padding: 2px 9px;
  border-radius: 999px;
}
.d-desc {
  margin: 10px 0 8px;
  font-size: 13px;
  line-height: 1.7;
  color: #475569;
  white-space: pre-wrap;
  word-break: break-word;
}
.d-meta { font-size: 11px; color: #94a3b8; line-height: 1.6; word-break: break-all; }

/* AI 图文讲解小窗 */
.explain-box {
  margin-top: 12px;
  border: 1px solid #e6eaf1;
  border-radius: 12px;
  background: #f9fafc;
  overflow: hidden;
}
.explain-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 9px 8px 10px;
  background: #fff;
  border-bottom: 1px solid #eef1f5;
}
.explain-heading { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 700; color: #334155; white-space: nowrap; }
.explain-heading svg { color: #6366f1; }
.explain-count {
  margin-left: auto;
  font-size: 10.5px;
  color: #64748b;
  background: #f1f5f9;
  border-radius: 999px;
  padding: 1px 7px;
  white-space: nowrap;
}
.explain-regen {
  border: 0;
  background: transparent;
  color: #2563eb;
  font-size: 11px;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 6px;
  white-space: nowrap;
  font-family: inherit;
}
.explain-regen:hover { background: #eff6ff; }
.explain-loading {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 16px 12px;
  font-size: 12.5px;
  color: #475569;
  line-height: 1.6;
}
.explain-loading .spinner { width: 16px; height: 16px; border-width: 2px; flex: none; }
.explain-loading-tip { font-size: 11px; color: #94a3b8; margin-top: 2px; }
.explain-error {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  font-size: 12px;
  color: #b91c1c;
  line-height: 1.6;
}
.explain-empty { padding: 16px 12px; text-align: center; font-size: 12.5px; color: #64748b; }
.explain-empty p { margin: 0 0 10px; line-height: 1.6; }
.explain-window { background: #fff; }
.explain-cover {
  position: relative;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 13px 12px;
  color: #fff;
  overflow: hidden;
}
.explain-cover::after {
  content: '';
  position: absolute;
  right: -26px;
  bottom: -32px;
  width: 96px;
  height: 96px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.07);
  pointer-events: none;
}
.explain-cover::before {
  content: '';
  position: absolute;
  right: 36px;
  top: -30px;
  width: 62px;
  height: 62px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.06);
  pointer-events: none;
}
.cover-art {
  flex: none;
  width: 54px;
  height: 54px;
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(255, 255, 255, 0.25);
  display: grid;
  place-items: center;
  position: relative;
  z-index: 1;
}
.cover-text { min-width: 0; position: relative; z-index: 1; }
.cover-eyebrow {
  font-size: 10px;
  letter-spacing: 0.06em;
  opacity: 0.78;
  margin-bottom: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cover-title { font-size: 16px; font-weight: 800; line-height: 1.35; word-break: break-word; }
.cover-sub { margin-top: 4px; font-size: 11.5px; line-height: 1.55; opacity: 0.92; word-break: break-word; }
.cover-keywords { margin-top: 6px; display: flex; flex-wrap: wrap; gap: 4px; }
.cover-keywords span {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.18);
  border: 1px solid rgba(255, 255, 255, 0.15);
}
.explain-sections { padding: 10px 11px 3px; display: flex; flex-direction: column; gap: 9px; }
.explain-section { display: flex; gap: 8px; align-items: flex-start; }
.ex-ico {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  background: #eef2ff;
  color: #4f46e5;
  margin-top: 1px;
}
.ex-ico.ico-definition { background: #eff6ff; color: #2563eb; }
.ex-ico.ico-idea { background: #faf5ff; color: #9333ea; }
.ex-ico.ico-steps { background: #ecfeff; color: #0891b2; }
.ex-ico.ico-example { background: #fff7ed; color: #ea580c; }
.ex-ico.ico-link { background: #eef2ff; color: #4f46e5; }
.ex-ico.ico-tip { background: #f0fdf4; color: #16a34a; }
.ex-ico.ico-flash { background: #fefce8; color: #ca8a04; }
.ex-body { min-width: 0; }
.ex-heading { font-size: 12px; font-weight: 700; color: #334155; margin-bottom: 2px; line-height: 1.4; }
.ex-text { font-size: 12px; line-height: 1.72; color: #556070; word-break: break-word; }
.explain-takeaway {
  margin: 2px 11px 0;
  padding: 8px 9px;
  display: flex;
  gap: 6px;
  align-items: flex-start;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 9px;
  font-size: 11.5px;
  line-height: 1.6;
  color: #854d0e;
}
.takeaway-star { color: #d97706; flex: none; font-size: 11px; line-height: 1.6; }
.explain-foot {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 11px 10px;
  font-size: 10px;
  color: #94a3b8;
  line-height: 1.5;
}
.explain-mode { color: #64748b; background: #f1f5f9; border-radius: 999px; padding: 1px 7px; white-space: nowrap; }
.explain-mode.llm { color: #1d4ed8; background: #eff6ff; }

.d-section-title { margin-top: 14px; font-size: 12px; font-weight: 600; color: #64748b; }
.rel-list { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.rel-list li {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 12.5px;
  background: #f8fafc;
  border-radius: 8px;
  padding: 5px 7px;
  line-height: 1.5;
}
.rel-list a { color: #2563eb; cursor: pointer; word-break: break-word; }
.rel-list a:hover { text-decoration: underline; }
.rel-tag { font-size: 11px; background: #eef2ff; color: #4f46e5; padding: 1px 7px; border-radius: 6px; }
.rel-arrow { color: #94a3b8; font-size: 11px; }
.rel-self { color: #64748b; }
.rel-empty { color: #94a3b8; font-size: 12px; background: transparent; padding: 4px 0; }
.mini-del {
  margin-left: auto;
  border: 0;
  background: transparent;
  color: #cbd5e1;
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  padding: 0 2px;
}
.mini-del:hover { color: #dc2626; }
.d-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; padding-top: 12px; border-top: 1px solid #f1f5f9; }

.edge-endpoints { display: flex; flex-direction: column; align-items: center; gap: 8px; margin: 14px 0; }
.ep-node {
  display: inline-block;
  padding: 6px 14px;
  border-radius: 10px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  text-align: center;
  word-break: break-word;
}
.ep-node:hover { background: #dbeafe; }
.ep-arrow { font-size: 12px; color: #64748b; }

/* Toast */
.toast-wrap { position: absolute; bottom: 46px; left: 50%; transform: translateX(-50%); z-index: 5; pointer-events: none; }
.toast {
  padding: 8px 16px;
  border-radius: 10px;
  font-size: 13px;
  box-shadow: 0 4px 16px rgba(15, 23, 42, 0.15);
  white-space: nowrap;
  max-width: 90vw;
  overflow: hidden;
  text-overflow: ellipsis;
}
.toast.ok { background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0; }
.toast.err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.toast-enter-active, .toast-leave-active { transition: opacity 0.2s, transform 0.2s; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translateY(-6px); }

/* 弹窗 */
.overlay {
  position: absolute;
  inset: 0;
  background: rgba(15, 23, 42, 0.35);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 10;
  padding: 16px;
}
.modal {
  width: 420px;
  max-width: 100%;
  max-height: 90%;
  overflow-y: auto;
  background: #fff;
  border-radius: 14px;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.25);
  padding: 20px 22px;
  cursor: default;
}
.modal.small { width: 360px; }
.modal h3 { margin: 0 0 14px; font-size: 16px; }
.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-bottom: 12px;
  font-size: 12.5px;
  color: #475569;
}
.field input, .field select, .field textarea {
  font: inherit;
  font-size: 14px;
  color: #1f2329;
  padding: 8px 10px;
  border: 1px solid #dbe0e7;
  border-radius: 8px;
  background: #fafbfc;
  outline: none;
  resize: vertical;
}
.field input:focus, .field select:focus, .field textarea:focus { border-color: #3b82f6; background: #fff; }
.form-hint { margin: -4px 0 10px; font-size: 11.5px; color: #94a3b8; line-height: 1.6; }
.form-hint.warn { color: #92400e; background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: 7px 9px; margin-top: 0; }
.form-error {
  margin: 8px 0 0;
  font-size: 12.5px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  padding: 7px 10px;
}
.confirm-text { margin: 0 0 18px; font-size: 13.5px; line-height: 1.7; color: #475569; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }

.async-job-panel { flex: none; padding: 7px 16px 8px; background: #f8fffd; border-bottom: 1px solid #dff5ef; }
.async-job-panel-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 4px; font-size: 11px; color: #5d7c76; }
.async-job-panel-head strong { font-size: 11.5px; color: #0f766e; }
.async-job-row { display: flex; align-items: center; gap: 8px; padding: 3px 0; font-size: 11px; color: #4b625e; min-width: 0; }
.async-job-status { flex: none; padding: 1px 6px; border-radius: 999px; background: #e6f7f2; color: #0f766e; font-size: 10px; font-weight: 600; }
.async-job-row.queued .async-job-status { background: #fef3c7; color: #92400e; }
.async-job-row.failed .async-job-status { background: #fee2e2; color: #b91c1c; }
.async-job-row.succeeded .async-job-status { background: #dcfce7; color: #166534; }
.async-job-title { flex: 0 1 auto; min-width: 0; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; color: #1f2f2c; }
.async-job-msg { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #7a8d89; }
.async-job-row.failed .async-job-msg { color: #b91c1c; }
.async-job-pct { flex: none; font-variant-numeric: tabular-nums; color: #0f766e; font-size: 10px; }

@media (max-width: 760px) {
  .dir-sidebar { width: 170px; }
  .dir-foot { display: none; }
  .dir-actions { display: inline-flex; }
  .g-curdir { display: none; }
  .detail-card { width: calc(100% - 24px); max-height: 52%; top: auto; bottom: 12px; right: 12px; }
  .stage-tip { display: none; }
  .zoom-ctrls { bottom: auto; top: 62px; }
}
</style>
