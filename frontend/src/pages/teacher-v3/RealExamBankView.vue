<template>
  <div class="tv3-page-shell" data-testid="tv3-real-exam-bank">
    <TeacherPageHeader title="高考真题库" subtitle="学生端同一底座 · 只读检索 · 按需导入教师题库" icon="📝">
      <router-link to="/teacher-v3/bank" class="tv3-btn tv3-btn--sm" data-testid="real-exam-back">返回我的题库</router-link>
    </TeacherPageHeader>

    <div class="tv3-card">
      <div class="tv3-card__body" style="display: flex; flex-wrap: wrap; gap: 8px; align-items: center">
        <input v-model="query" class="tv3-input" style="width: 260px" placeholder="搜题干 / 来源 / 知识点" data-testid="real-exam-search" @keyup.enter="load" />
        <select v-model="qType" class="tv3-input" style="width: 108px" data-testid="real-exam-type">
          <option value="">全部题型</option>
          <option value="choice">选择</option>
          <option value="fill">填空</option>
          <option value="solve">解答</option>
        </select>
        <select v-model="difficulty" class="tv3-input" style="width: 104px">
          <option value="">全部难度</option>
          <option value="easy">易</option>
          <option value="medium">中</option>
          <option value="hard">难</option>
        </select>
        <input v-model.number="year" class="tv3-input" style="width: 92px" placeholder="年份" />
        <button class="tv3-btn tv3-btn--sm tv3-btn--primary" :disabled="loading" data-testid="real-exam-query" @click="load">{{ loading ? '检索中…' : '检索' }}</button>
        <span style="font-size: 12px; color: var(--tv3-ink4)">共 {{ total }} 题 · 数据来自学生端高考真题底座</span>
      </div>
    </div>

    <div class="tv3-card" style="margin-top: 12px">
      <div class="tv3-card__body" data-testid="real-exam-list">
        <div v-if="error" class="tv3-empty">{{ error }}</div>
        <div v-else-if="!loading && !items.length" class="tv3-empty">暂无匹配真题</div>
        <button
          v-for="q in items" :key="q.id" class="tv3-qrow" style="width: 100%; text-align: left"
          :data-testid="`real-exam-${q.id}`" @click="openDetail(q.id)"
        >
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <span class="tv3-tag tv3-tag--gold">{{ qTypeLabel(q.q_type) }}</span>
            <span v-if="q.year" class="tv3-tag">{{ q.year }}</span>
            <span v-if="q.difficulty" class="tv3-tag">{{ diffLabel(q.difficulty) }}</span>
            <span v-if="q.source" class="tv3-tag">{{ q.source }}</span>
          </div>
          <p style="margin: 8px 0 0; white-space: pre-wrap">{{ q.stem }}</p>
          <p v-if="q.kp_names.length" style="margin: 6px 0 0; font-size: 11.5px; color: var(--tv3-ink4)">
            {{ q.kp_names.join(' · ') }}
          </p>
        </button>
      </div>
    </div>

    <div v-if="detail" class="tv3-modal" data-testid="real-exam-detail" @click.self="detail = null">
      <div class="tv3-modal__box" style="width: min(760px, 92vw); max-height: 84vh; overflow: auto">
        <div class="tv3-modal__head">
          <span class="tv3-card__title">高考真题详情</span>
          <button class="tv3-btn tv3-btn--sm" @click="detail = null">×</button>
        </div>
        <div class="tv3-modal__body">
          <p style="white-space: pre-wrap; line-height: 1.8">{{ detail.stem }}</p>
          <div v-if="optionLines.length" style="margin-top: 10px">
            <p v-for="line in optionLines" :key="line" style="margin: 4px 0">{{ line }}</p>
          </div>
          <p v-if="detail.answer" style="margin-top: 14px"><b>答案：</b>{{ detail.answer }}</p>
          <p v-if="detail.analysis" style="margin-top: 8px; white-space: pre-wrap"><b>解析：</b>{{ detail.analysis }}</p>
          <p style="margin-top: 10px; font-size: 11.5px; color: var(--tv3-ink4)">来源：{{ detail.source || '高考真题' }} · {{ detail.year || '年份未标注' }}</p>
        </div>
        <div class="tv3-modal__foot">
          <button class="tv3-btn tv3-btn--sm" @click="detail = null">关闭</button>
          <button class="tv3-btn tv3-btn--sm tv3-btn--primary" :disabled="importing" data-testid="real-exam-import" @click="importCurrent">
            {{ importing ? '导入中…' : '导入我的题库' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { TeacherPageHeader } from '@/components/teacherV3/common'
import { useToastStore } from '@/stores/toast'
import { v3Api, type V3RealExamDetail, type V3RealExamItem } from '@/api/teacherV3'

const router = useRouter()
const toast = useToastStore()
const items = ref<V3RealExamItem[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
const query = ref('')
const qType = ref('')
const difficulty = ref('')
const year = ref<number | null>(null)
const detail = ref<V3RealExamDetail | null>(null)
const importing = ref(false)

const optionLines = computed(() => {
  const opts = detail.value?.options
  if (!opts) return []
  if (Array.isArray(opts)) return opts.map((v, i) => `${String.fromCharCode(65 + i)}. ${v}`)
  return Object.entries(opts).map(([k, v]) => `${k}. ${v}`)
})

function qTypeLabel(t: string) {
  return { choice: '选择', fill: '填空', solve: '解答', image: '图片' }[t] || t
}
function diffLabel(d: string) {
  return { easy: '易', medium: '中', hard: '难' }[d] || d
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const r = await v3Api.realExamBank.list({
      q: query.value.trim(), q_type: qType.value, difficulty: difficulty.value,
      year: typeof year.value === 'number' && Number.isFinite(year.value) ? year.value : undefined,
      page_size: 50,
    })
    items.value = r.data.items
    total.value = r.data.total
  } catch (e) {
    error.value = e instanceof Error ? e.message : '高考真题库暂时不可用'
    items.value = []
  } finally {
    loading.value = false
  }
}

async function openDetail(id: string) {
  try {
    detail.value = (await v3Api.realExamBank.detail(id)).data
  } catch {
    toast.error('题目详情加载失败')
  }
}

async function importCurrent() {
  if (!detail.value) return
  importing.value = true
  try {
    const r = await v3Api.realExamBank.importOne(detail.value.id)
    toast.success(r.data.imported ? '已导入我的题库' : '这道题已在你的题库中')
    detail.value = null
    router.push('/teacher-v3/bank')
  } catch {
    toast.error('导入失败，请稍后重试')
  } finally {
    importing.value = false
  }
}

onMounted(load)
</script>
