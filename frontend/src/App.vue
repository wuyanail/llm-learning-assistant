<script setup>
import { ref } from 'vue'
import { health, ask, upload } from './api'

const status = ref('检测中…')
const question = ref('')
const answer = ref('')
const sources = ref([])
const uploadMsg = ref('')

async function checkHealth() {
  try {
    const r = await health()
    status.value = JSON.stringify(r.data)
  } catch (e) {
    status.value = '后端未启动：' + e.message
  }
}
checkHealth()

async function submit() {
  if (!question.value.trim()) return
  answer.value = '查询中…'
  sources.value = []
  try {
    const r = await ask(question.value)
    answer.value = r.data.answer
    sources.value = r.data.sources || []
  } catch (e) {
    answer.value = '请求失败：' + e.message
  }
}

async function onUpload(ev) {
  const f = ev.target.files[0]
  if (!f) return
  uploadMsg.value = '上传中…'
  try {
    const r = await upload(f)
    uploadMsg.value = `已入库：${r.data.filename}（${r.data.chunks} 个片段）`
  } catch (e) {
    uploadMsg.value = '上传失败：' + e.message
  }
}
</script>

<template>
  <main class="wrap">
    <h1>LLM 学习助手</h1>
    <p class="status">后端状态：{{ status }}</p>

    <section>
      <h2>1. 上传课程资料（PDF / DOCX / TXT）</h2>
      <input type="file" accept=".pdf,.docx,.txt" @change="onUpload" />
      <p>{{ uploadMsg }}</p>
    </section>

    <section>
      <h2>2. 提问</h2>
      <textarea v-model="question" rows="3" placeholder="输入你的问题…"></textarea>
      <button @click="submit">提问</button>
    </section>

    <section v-if="answer">
      <h2>回答</h2>
      <p class="answer">{{ answer }}</p>
      <h3>引用来源</h3>
      <ul>
        <li v-for="(s, i) in sources" :key="i">
          {{ s.source }} · 片段 {{ s.chunk }} · 相似度 {{ s.score }}
        </li>
      </ul>
    </section>
  </main>
</template>

<style>
body {
  font-family: -apple-system, "Microsoft YaHei", sans-serif;
  margin: 0;
  background: #f5f6f8;
  color: #222;
}
.wrap { max-width: 760px; margin: 0 auto; padding: 24px; }
h1 { font-size: 24px; }
.status { color: #666; font-size: 13px; }
section {
  background: #fff;
  border-radius: 10px;
  padding: 16px 20px;
  margin: 16px 0;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}
h2 { font-size: 17px; margin: 0 0 10px; }
textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 10px;
  border: 1px solid #ddd;
  border-radius: 8px;
}
button {
  margin-top: 10px;
  padding: 8px 18px;
  background: #2f6fed;
  color: #fff;
  border: 0;
  border-radius: 8px;
  cursor: pointer;
}
.answer { white-space: pre-wrap; line-height: 1.7; }
ul { font-size: 13px; color: #555; }
</style>
