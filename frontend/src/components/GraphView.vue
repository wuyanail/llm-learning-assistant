<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import {
  getGraph, extractGraph, clearGraph,
  createNode, updateNode, deleteNode,
  createEdge, updateEdge, deleteEdge,
} from '../api'

const emit = defineEmits(['ask'])

const graph = ref({ nodes: [], edges: [] })
const documents = ref([])
const loading = ref(true)
const extracting = ref(false)
const extractSource = ref('')
const stageEl = ref(null)
const selected = ref(null) // { kind: 'node' | 'edge', id }
const toast = ref({ show: false, text: '', kind: 'ok' })
const modal = ref(null)
const confirmState = ref(null)

let toastTimer = null

const CATEGORIES = ['概念', '方法', '技术', '工具', '其他']
const RELATIONS = ['包含', '属于', '基于', '依赖', '使用', '组成', '用于', '相关']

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
    return
  }
  alpha = relayout ? 1 : Math.max(alpha, 0.8)
  startSim()
}

async function loadGraph(relayout = false) {
  try {
    const r = await getGraph()
    applyGraph(r.data, relayout)
  } catch (e) {
    showToast('加载图谱失败：' + errMsg(e), 'err')
  } finally {
    loading.value = false
  }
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

// ------------------------------------------------------------ 抽取 / 清空
async function runExtract() {
  if (extracting.value) return
  extracting.value = true
  try {
    const r = await extractGraph(extractSource.value || null)
    const d = r.data
    applyGraph(d, false)
    const modeTxt = d.mode === 'llm' ? '大模型抽取' : '规则抽取'
    if (d.created_nodes === 0 && d.created_edges === 0) {
      showToast(`抽取完成（${modeTxt}）：没有发现新的知识点或关系`)
    } else {
      showToast(`抽取完成（${modeTxt}）：新增 ${d.created_nodes} 个知识点、${d.created_edges} 条关系`)
    }
  } catch (e) {
    showToast('抽取失败：' + errMsg(e), 'err')
  } finally {
    extracting.value = false
  }
}

function askClearGraph() {
  if (!graph.value.nodes.length && !graph.value.edges.length) {
    showToast('图谱已经是空的')
    return
  }
  confirmState.value = {
    text: `确定清空整个知识图谱吗？将删除 ${graph.value.nodes.length} 个知识点和 ${graph.value.edges.length} 条关系，且不可恢复。`,
    run: async () => {
      try {
        const r = await clearGraph()
        selected.value = null
        applyGraph(r.data, true)
        showToast('已清空知识图谱')
      } catch (e) {
        showToast('清空失败：' + errMsg(e), 'err')
      }
    },
  }
}

async function runConfirm() {
  const c = confirmState.value
  confirmState.value = null
  if (c && c.run) await c.run()
}

// ------------------------------------------------------------ 表单：新增 / 编辑
const modalTitle = computed(() => {
  const m = modal.value
  if (!m) return ''
  if (m.type === 'node') return m.mode === 'create' ? '添加知识点' : '编辑知识点'
  return m.mode === 'create' ? '添加关系' : '编辑关系'
})

function openCreateNode() {
  modal.value = {
    type: 'node',
    mode: 'create',
    data: { name: '', category: '概念', description: '' },
    error: '',
    saving: false,
  }
}

function openEditNode(node) {
  modal.value = {
    type: 'node',
    mode: 'edit',
    id: node.id,
    data: { name: node.name || '', category: node.category || '概念', description: node.description || '' },
    error: '',
    saving: false,
  }
}

function openCreateEdge(prefillFrom = '') {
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
    }
    m.saving = true
    try {
      const r = m.mode === 'create' ? await createNode(payload) : await updateNode(m.id, payload)
      modal.value = null
      applyGraph(r.data, false)
      if (m.mode === 'create' && r.data.node) selected.value = { kind: 'node', id: r.data.node.id }
      showToast(m.mode === 'create' ? '已添加知识点' : '已保存修改')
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
        <span class="g-count">{{ graph.nodes.length }} 个知识点 · {{ graph.edges.length }} 条关系</span>
      </div>
      <div class="g-actions">
        <div class="extract-group">
          <select v-model="extractSource" :disabled="extracting || !documents.length" title="选择抽取范围">
            <option value="">全部资料</option>
            <option v-for="d in documents" :key="d.source" :value="d.source">{{ d.source }}（{{ d.chunks }} 段）</option>
          </select>
          <button class="btn primary" :disabled="extracting || !documents.length" @click="runExtract">
            {{ extracting ? '抽取中…' : '从资料抽取' }}
          </button>
        </div>
        <button class="btn" @click="openCreateNode">＋ 知识点</button>
        <button class="btn" :disabled="graph.nodes.length < 2" @click="openCreateEdge()">＋ 关系</button>
        <button class="btn" :disabled="!graph.nodes.length" @click="relayout">重新布局</button>
        <button class="btn danger-ghost" :disabled="!graph.nodes.length && !graph.edges.length" @click="askClearGraph">清空</button>
      </div>
    </div>

    <div v-if="!documents.length" class="doc-hint">
      还没有上传课程资料：请先到「对话」页上传 PDF / DOCX / TXT，再回来抽取知识图谱；也可以先手动添加知识点。
    </div>

    <div
      ref="stageEl"
      class="stage-wrap"
      @wheel.prevent="onWheel"
      @pointerdown="onStageDown"
      @pointermove="onStageMove"
      @pointerup="onStageUp"
      @pointercancel="onStageUp"
    >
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

      <div v-else-if="!graph.nodes.length && !extracting" class="empty-state">
        <div class="empty-icon">◈</div>
        <h3>还没有知识图谱</h3>
        <p v-if="documents.length">点击上方「从资料抽取」，自动从已上传的课程资料中提取知识点与关系；也可以手动添加知识点。</p>
        <p v-else>在「对话」页上传课程资料后即可自动抽取知识点与关系；也可以点击上方「＋ 知识点」手动开始绘制。</p>
      </div>

      <div v-if="extracting" class="busy">
        <span class="spinner"></span>
        <span>正在从资料中抽取知识点与关系…</span>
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
          来源：{{ selectedNode.source || '未知' }}
          <span v-if="selectedNode.created_at"> · {{ selectedNode.created_at }}</span>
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
            <button class="mini-del" title="删除该关系" @click="removeEdge(item.id)">×</button>
          </li>
          <li v-if="!selectedNodeEdges.length" class="rel-empty">暂无关联关系，可点击「＋ 关系」连接其他知识点。</li>
        </ul>
        <div class="d-actions">
          <button class="btn primary" @click="askAbout(selectedNode)">向 AI 提问</button>
          <button class="btn" @click="openEditNode(selectedNode)">编辑</button>
          <button class="btn danger" @click="confirmDeleteSelected">删除</button>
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
        <div class="d-actions">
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

    <!-- 新增 / 编辑弹窗 -->
    <div v-if="modal" class="overlay" @click.self="modal = null" @pointerdown.stop @wheel.stop>
      <div class="modal">
        <h3>{{ modalTitle }}</h3>

        <template v-if="modal.type === 'node'">
          <label class="field">名称
            <input v-model="modal.data.name" maxlength="24" placeholder="例如：卷积神经网络" @keydown.enter.prevent="submitModal" />
          </label>
          <label class="field">分类
            <input v-model="modal.data.category" list="g-cat-list" maxlength="16" placeholder="概念" />
            <datalist id="g-cat-list"><option v-for="c in CATEGORIES" :key="c" :value="c" /></datalist>
          </label>
          <label class="field">描述
            <textarea v-model="modal.data.description" rows="3" maxlength="400" placeholder="一句话解释该知识点（可选）"></textarea>
          </label>
        </template>

        <template v-else>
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
          <p class="form-hint">方向：起点 ── 关系 ──▶ 终点。例如「深度学习」属于「机器学习」。</p>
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
  left: 12px;
  top: 10px;
  font-size: 11px;
  color: #94a3b8;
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
  width: 300px;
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
.toast-wrap { position: absolute; top: 12px; left: 50%; transform: translateX(-50%); z-index: 5; pointer-events: none; }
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

@media (max-width: 720px) {
  .detail-card { width: calc(100% - 24px); max-height: 52%; top: auto; bottom: 12px; right: 12px; }
  .stage-tip { display: none; }
  .zoom-ctrls { bottom: auto; top: 10px; }
}
</style>
