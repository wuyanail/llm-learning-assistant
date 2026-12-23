// 全局后台任务轮询 store（所有页面共享）
import { reactive, computed } from 'vue'
import { listJobs } from './api'

export const jobState = reactive({
  jobs: [],
  loading: false,
  loaded: false,
  error: '',
})

let timer = null
let inFlight = false

export function isJobActive(job) {
  return job && (job.status === 'queued' || job.status === 'running')
}

export const activeJobs = computed(() => jobState.jobs.filter(isJobActive))

export async function refreshJobs() {
  if (inFlight) return
  inFlight = true
  try {
    const r = await listJobs({ limit: 50 })
    jobState.jobs = r.data?.jobs || []
    jobState.loaded = true
    jobState.error = ''
  } catch (e) {
    jobState.error = e.response?.data?.detail || e.message || '后台任务状态加载失败'
  } finally {
    inFlight = false
  }
}

export function addLocalJob(job) {
  if (!job || !job.id) return
  jobState.jobs = [job, ...jobState.jobs.filter((j) => j.id !== job.id)]
  jobState.loaded = true
}

export function startJobPolling() {
  if (timer) return
  jobState.loading = true
  refreshJobs().finally(() => { jobState.loading = false })
  timer = setInterval(refreshJobs, 1500)
}

export function stopJobPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
  jobState.jobs = []
  jobState.loading = false
  jobState.loaded = false
  jobState.error = ''
}

export function useJobs() {
  return { jobState, activeJobs, refreshJobs, addLocalJob }
}
