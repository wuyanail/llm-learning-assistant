import axios from 'axios'

const http = axios.create({ baseURL: '/', timeout: 120000 })

export const health = () => http.get('/health')
export const ask = (question) => http.post('/api/qa/ask', { question })
export const upload = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return http.post('/api/documents/upload', fd)
}

// ---------------- 知识图谱 ----------------
export const getGraph = () => http.get('/api/graph')
export const extractGraph = (source = null) => http.post('/api/graph/extract', { source })
export const clearGraph = () => http.delete('/api/graph')
export const createNode = (payload) => http.post('/api/graph/nodes', payload)
export const updateNode = (id, payload) => http.put(`/api/graph/nodes/${id}`, payload)
export const deleteNode = (id) => http.delete(`/api/graph/nodes/${id}`)
export const createEdge = (payload) => http.post('/api/graph/edges', payload)
export const updateEdge = (id, payload) => http.put(`/api/graph/edges/${id}`, payload)
export const deleteEdge = (id) => http.delete(`/api/graph/edges/${id}`)

/**
 * 流式问答：通过 fetch + ReadableStream 读取后端 SSE。
 * 回调：onSources(来源数组) / onToken(文本片段) / onDone()
 */
export async function askStream(question, { onSources, onToken, onDone } = {}) {
  const resp = await fetch('/api/qa/ask/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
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
