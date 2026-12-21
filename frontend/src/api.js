import axios from 'axios'

const http = axios.create({ baseURL: '/', timeout: 120000 })

export const health = () => http.get('/health')
export const ask = (question) => http.post('/api/qa/ask', { question })
export const upload = (file) => {
  const fd = new FormData()
  fd.append('file', file)
  return http.post('/api/documents/upload', fd)
}
