import axios from 'axios'

const http = axios.create({ baseURL: '/', timeout: 120000 })

// 登录态：本地保存 Bearer token；同时后端登录会写入 HttpOnly Cookie（图片/附件 <img> 同源自动携带）
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('llm_auth_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})
http.interceptors.response.use(
  (r) => r,
  (err) => {
    const url = String(err.config?.url || '')
    if (err.response?.status === 401 && !url.includes('/api/auth/')) {
      window.dispatchEvent(new CustomEvent('llm-auth-expired'))
    }
    return Promise.reject(err)
  },
)

// ---------------- 对话历史（按登录用户保存） ----------------
export const listChats = () => http.get('/api/chats')
export const createChat = (title = '') => http.post('/api/chats', { title })
export const getChat = (id) => http.get(`/api/chats/${id}`)
export const appendChatMessage = (id, payload) => http.post(`/api/chats/${id}/messages`, payload)
export const deleteChat = (id) => http.delete(`/api/chats/${id}`)

// ---------------- 账号与权限 ----------------
export const getAuthMe = () => http.get('/api/auth/me')
export const loginAccount = (username, password) => http.post('/api/auth/login', { username, password })
export const registerAccount = (payload) => http.post('/api/auth/register', payload)
export const logoutAccount = () => http.post('/api/auth/logout')
export const changeOwnPassword = (old_password, new_password) => http.post('/api/auth/change-password', { old_password, new_password })
export const cancelOwnAccount = (password) => http.post('/api/auth/cancel-account', { password })
export const getProfileActivity = () => http.get('/api/profile/activity')
export const getAdminMonitoring = (days = 30) => http.get('/api/admin/monitoring', { params: { days } })
export const listAuthUsers = () => http.get('/api/auth/users')
export const createAuthUser = (payload) => http.post('/api/auth/users', payload)
export const updateAuthUser = (id, payload) => http.patch(`/api/auth/users/${id}`, payload)
export const deleteAuthUser = (id) => http.delete(`/api/auth/users/${id}`)

export const health = () => http.get('/health')
export const ask = (question, history = []) => http.post('/api/qa/ask', { question, history })
export const upload = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return http.post('/api/documents/upload', fd)
}
// 异步上传：立即返回后台任务，解析/向量化在服务端后台线程执行
export const uploadDocumentAsync = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return http.post('/api/documents/upload-async', fd, { timeout: 120000 })
}
export const listJobs = (params = {}) => http.get('/api/jobs', { params })
export const getJob = (id) => http.get(`/api/jobs/${id}`)

// ---------------- 知识图谱 ----------------
// directoryId 为空时后端默认返回首个目录；每个目录的知识点与关系相互独立
export const getGraph = (directoryId) =>
  http.get('/api/graph', { params: directoryId ? { directory_id: directoryId } : {} })

export const extractGraph = (source = null, directoryId = null) =>
  http.post('/api/graph/extract', { source, directory_id: directoryId || null })

// 直接上传 PDF / DOCX / PPTX / TXT / MD：解析 → AI/规则抽取主要知识点 → 当前目录去重合并
export const uploadGraphFile = (file, directoryId = null, useAi = true) => {
  const fd = new FormData()
  fd.append('file', file)
  if (directoryId) fd.append('directory_id', directoryId)
  fd.append('use_ai', useAi ? 'true' : 'false')
  fd.append('add_to_kb', 'true')
  return http.post('/api/graph/upload', fd, { timeout: 600000 })
}
export const uploadGraphFileAsync = (file, directoryId = null, useAi = true) => {
  const fd = new FormData()
  fd.append('file', file)
  if (directoryId) fd.append('directory_id', directoryId)
  fd.append('use_ai', useAi ? 'true' : 'false')
  fd.append('add_to_kb', 'true')
  return http.post('/api/graph/upload-async', fd, { timeout: 120000 })
}
export const extractGraphAsync = (source = null, directoryId = null) =>
  http.post('/api/graph/extract-async', { source, directory_id: directoryId || null })

export const clearGraph = (directoryId) =>
  http.delete('/api/graph', { params: directoryId ? { directory_id: directoryId } : {} })

// 关键词搜索：传 directoryId 仅搜索当前目录，不传则全局搜索所有目录
export const searchGraph = (q, directoryId = null) =>
  http.get('/api/graph/search', {
    params: directoryId ? { q, directory_id: directoryId } : { q },
  })

// 分类目录
export const listDirectories = () => http.get('/api/graph/directories')
export const createDirectory = (name) => http.post('/api/graph/directories', { name })
export const renameDirectory = (id, name) => http.put(`/api/graph/directories/${id}`, { name })
export const deleteDirectory = (id, cascade = false) =>
  http.delete(`/api/graph/directories/${id}`, { params: cascade ? { cascade: 'true' } : {} })

export const createNode = (payload) => http.post('/api/graph/nodes', payload)
export const updateNode = (id, payload) => http.put(`/api/graph/nodes/${id}`, payload)
export const deleteNode = (id) => http.delete(`/api/graph/nodes/${id}`)

// AI 图文讲解（简约版，全部可见文字硬上限 1000 字）
export const getNodeExplanation = (nodeId) => http.get(`/api/graph/nodes/${nodeId}/explain`)
export const generateNodeExplanation = (nodeId, regenerate = false) =>
  http.post(`/api/graph/nodes/${nodeId}/explain`, { regenerate })
export const createEdge = (payload) => http.post('/api/graph/edges', payload)
export const updateEdge = (id, payload) => http.put(`/api/graph/edges/${id}`, payload)
export const deleteEdge = (id) => http.delete(`/api/graph/edges/${id}`)

// ---------------- 模拟考试 ----------------
export const getExamOptions = () => http.get('/api/exams/options')
export const listExams = () => http.get('/api/exams')
export const generateExam = (payload) => http.post('/api/exams', payload, { timeout: 300000 })
export const getExam = (id) => http.get(`/api/exams/${id}`)
export const startExam = (id) => http.post(`/api/exams/${id}/start`)
export const saveExamAnswers = (id, answers) => http.put(`/api/exams/${id}/answers`, { answers })
export const submitExam = (id, payload = {}) => http.post(`/api/exams/${id}/submit`, payload, { timeout: 300000 })
export const deleteExam = (id) => http.delete(`/api/exams/${id}`)

// ---------------- 题目仓库 ----------------
export const getQuestionBankStats = () => http.get('/api/question-bank/stats')
export const listQuestionBank = (params = {}) => http.get('/api/question-bank/questions', { params })
export const getQuestionBankQuestion = (id) => http.get(`/api/question-bank/questions/${id}`)
export const submitQuestionBankQuestion = (payload) => http.post('/api/question-bank/submissions', payload)
export const getMyQuestionBankSubmissions = () => http.get('/api/question-bank/submissions/mine')
export const listQuestionBankSubmissions = (params = {}) => http.get('/api/question-bank/submissions', { params })
export const reviewQuestionBankSubmission = (id, payload) => http.post(`/api/question-bank/submissions/${id}/review`, payload)
export const importQuestionBank = (formData) =>
  http.post('/api/question-bank/import', formData, { timeout: 600000 })
export const importQuestionBankAsync = (formData) =>
  http.post('/api/question-bank/import-async', formData, { timeout: 120000 })
export const deleteQuestionBankSource = (sourceId) =>
  http.delete(`/api/question-bank/sources/${sourceId}`)
export const createQuestionBankQuestion = (payload) => http.post('/api/question-bank/questions', payload)
export const updateQuestionBankQuestion = (id, payload) => http.put(`/api/question-bank/questions/${id}`, payload)
export const uploadQuestionBankImage = (questionId, target, files) => {
  const form = new FormData()
  form.append('target', target)
  files.forEach((file) => form.append('files', file))
  return http.post(`/api/question-bank/questions/${questionId}/images`, form, { timeout: 120000 })
}
export const deleteQuestionBankImage = (imageId) => http.delete(`/api/question-bank/images/${imageId}`)
export const setQuestionBankReview = (id, needs_review = false) => http.post(`/api/question-bank/questions/${id}/review`, { needs_review })
export const clearQuestionBankReviews = () => http.post('/api/question-bank/reviews/clear')

// 图谱共享 / 管理员审核
export const submitGraphDirectoryShare = (id) => http.post(`/api/graph/directories/${id}/share`)
export const withdrawGraphDirectoryShare = (id) => http.post(`/api/graph/directories/${id}/unshare`)
export const listAdminGraphShares = (status = 'pending') => http.get('/api/admin/graph-shares', { params: { status } })
export const reviewAdminGraphShare = (id, payload) => http.post(`/api/admin/graph-shares/${id}/review`, payload)

/**
 * 流式问答：通过 fetch + ReadableStream 读取后端 SSE。
 * 回调：onSources(来源数组) / onToken(文本片段) / onDone()
 */
export async function askStream(question, { onSources, onToken, onDone, history = [] } = {}) {
  const token = localStorage.getItem('llm_auth_token')
  const resp = await fetch('/api/qa/ask/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify({ question, history }),
  })
  if (!resp.ok || !resp.body) {
    let detail = resp.statusText
    try { detail = (await resp.json()).detail || detail } catch { /* ignore */ }
    throw new Error(detail)
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    const events = buf.split('\n\n')
    buf = events.pop() || ''
    for (const ev of events) {
      for (const line of ev.split('\n')) {
        if (!line.startsWith('data:')) continue
        const data = line.slice(5).trim()
        if (!data) continue
        let obj
        try { obj = JSON.parse(data) } catch { continue }
        if (obj.type === 'sources') onSources && onSources(obj.sources || [])
        else if (obj.type === 'token') onToken && onToken(obj.content || '')
        else if (obj.type === 'done') onDone && onDone()
      }
    }
  }
  onDone && onDone()
}
