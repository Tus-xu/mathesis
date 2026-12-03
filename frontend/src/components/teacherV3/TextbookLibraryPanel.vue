<template>
  <Teleport to="body">
    <div v-if="open" class="pc-lib__scrim" @click.self="emit('close')">
      <aside class="pc-lib" role="dialog" aria-modal="true" aria-label="教材库" data-testid="textbook-library-panel">
        <header class="pc-lib__head">
          <div>
            <div class="pc-lib__eyebrow">教材库 · 知识地基</div>
            <h2>教材、知识点与先修路径</h2>
            <p>引用真实教材切片 / 知识库检索 / 知识图谱；不生成假 citation。</p>
          </div>
          <button type="button" class="pc-lib__close" aria-label="关闭" @click="emit('close')">×</button>
        </header>

        <div class="pc-lib__tabs" role="tablist">
          <button
            v-for="t in TABS"
            :key="t.key"
            type="button"
            class="pc-lib__tab"
            :class="{ 'is-active': tab === t.key }"
            role="tab"
            :aria-selected="tab === t.key"
            @click="switchTab(t.key)"
          >{{ t.label }}</button>
        </div>

        <div class="pc-lib__body">
          <!-- 教材：真实授权目录 + 章节 + 原文 -->
          <template v-if="tab === 'textbook'">
            <div class="pc-lib__split">
              <div class="pc-lib__books">
                <div v-if="booksLoading" class="pc-lib__hint">读取教材目录…</div>
                <div v-else-if="booksError" class="pc-lib__hint is-error">{{ booksError }}</div>
                <button
                  v-for="b in books"
                  :key="b.source_id"
                  type="button"
                  class="pc-lib__book"
                  :class="{ 'is-active': b.source_id === activeBookId }"
                  @click="selectBook(b.source_id)"
                >
                  <b>{{ b.book_name }}</b>
                  <small>{{ b.volume || '' }} · {{ b.section_count }} 节</small>
                </button>
                <div v-if="!booksLoading && !books.length && !booksError" class="pc-lib__hint">当前账号没有可见授权教材</div>
              </div>
              <div class="pc-lib__sections">
                <input v-model="sectionQuery" class="pc-lib__search" placeholder="筛选章节，如 5.4.1 正弦函数" />
                <div v-if="sectionsLoading" class="pc-lib__hint">读取章节目录…</div>
                <div v-else-if="sectionsError" class="pc-lib__hint is-error">{{ sectionsError }}</div>
                <button
                  v-for="s in filteredSections"
                  :key="s.id"
                  type="button"
                  class="pc-lib__section"
                  :class="{ 'is-active': activeSection?.id === s.id }"
                  @click="openSection(s)"
                >
                  <span>{{ s.title || s.section_path }}</span>
                  <span class="pc-lib__section-go">读取 →</span>
                </button>
                <div v-if="!sectionsLoading && !filteredSections.length" class="pc-lib__hint">没有匹配章节</div>
              </div>
            </div>
            <div v-if="activeSection" class="pc-lib__viewer">
              <div class="pc-lib__viewer-head">
                <b>{{ activeSection.title || activeSection.section_path }}</b>
                <span>{{ activeBook?.book_name }}</span>
                <button type="button" class="pc-lib__quote" @click="quote(sectionQuoteText, sectionLocator)">引用到对话</button>
              </div>
              <div v-if="viewLoading" class="pc-lib__hint">读取教材原文…</div>
              <div v-else-if="viewError" class="pc-lib__hint is-error">{{ viewError }}</div>
              <div v-else-if="viewText" class="pc-lib__text">{{ viewText }}</div>
              <div v-else class="pc-lib__hint">当前没有可读取的原文；仍可引用章节标题。</div>
            </div>
          </template>

          <!-- 知识库：8000 /api/kb/retrieve 真实切片 -->
          <template v-else-if="tab === 'kb'">
            <div class="pc-lib__searchrow">
              <input v-model="kbQuery" class="pc-lib__search" placeholder="检索知识库，如 正弦函数 五点法" @keydown.enter="searchKb" />
              <button type="button" class="pc-lib__primary" :disabled="kbLoading || !kbQuery.trim()" @click="searchKb">检索</button>
            </div>
            <div v-if="kbLoading" class="pc-lib__hint">知识库检索中…</div>
            <div v-else-if="kbError" class="pc-lib__hint is-error">{{ kbError }}</div>
            <div v-else-if="kbChunks.length" class="pc-lib__results">
              <article v-for="c in kbChunks" :key="c.chunk_id" class="pc-lib__result">
                <div class="pc-lib__result-head">
                  <b>{{ c.doc_title || '知识库切片' }}</b>
                  <span>{{ c.score?.toFixed(2) }}</span>
                </div>
                <p>{{ c.content }}</p>
                <div class="pc-lib__result-actions">
                  <button type="button" @click="quote(c.content, c.doc_title || '知识库')">引用到对话</button>
                </div>
              </article>
            </div>
            <div v-else class="pc-lib__hint">输入关键词检索真实知识库；无命中会如实显示。</div>
          </template>

          <!-- 图谱：8000 知识点树 + 先修链 -->
          <template v-else>
            <div class="pc-lib__searchrow">
              <input v-model="kgQuery" class="pc-lib__search" placeholder="筛选知识点，如 正弦/函数/图象" />
              <button type="button" class="pc-lib__ghost" :disabled="kgLoading" @click="loadKg">刷新图谱</button>
            </div>
            <div v-if="kgLoading" class="pc-lib__hint">读取知识图谱…</div>
            <div v-else-if="kgError" class="pc-lib__hint is-error">{{ kgError }}</div>
            <div v-else class="pc-lib__kg">
              <div class="pc-lib__kg-list">
                <button
                  v-for="n in filteredKgNodes"
                  :key="n.code"
                  type="button"
                  class="pc-lib__kg-node"
                  :class="{ 'is-active': selectedNode?.code === n.code }"
                  @click="selectKgNode(n)"
                >
                  <span>{{ n.name }}</span>
                  <small>{{ n.code }}</small>
                </button>
                <div v-if="!filteredKgNodes.length" class="pc-lib__hint">没有匹配知识点</div>
              </div>
              <div class="pc-lib__kg-detail">
                <template v-if="selectedNode">
                  <b>{{ selectedNode.name }}</b>
                  <small>{{ selectedNode.code }} · {{ selectedNode.grade || '高中' }}</small>
                  <div v-if="depsLoading" class="pc-lib__hint">读取先修链…</div>
                  <div v-else-if="depsError" class="pc-lib__hint is-error">{{ depsError }}</div>
                  <ol v-else-if="deps.length" class="pc-lib__deps">
                    <li v-for="d in deps" :key="d.kp_code">{{ d.kp_name || d.kp_code }}</li>
                  </ol>
                  <div v-else class="pc-lib__hint">当前节点没有已审批先修边（不伪造）。</div>
                  <button type="button" class="pc-lib__quote" @click="quote(selectedNode.name, `知识图谱 · ${selectedNode.code}`)">引用到对话</button>
                </template>
                <div v-else class="pc-lib__hint">选择一个知识点查看真实先修链。</div>
              </div>
            </div>
          </template>
        </div>

        <footer class="pc-lib__foot">
          <span>“引用到对话”会把真实出处/片段写入输入框，不直接改动课件或教案。</span>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api/client'
import { v3Api, type V3TextbookSection, type V3TextbookSource } from '@/api/teacherV3'
import { fetchTextbookView, type PrepTextbookView } from '@/features/teacher-prep-center/api/prepCenterApi'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()
const prep = usePrepSessionStore()

const TABS = [
  { key: 'textbook' as const, label: '教材' },
  { key: 'kb' as const, label: '知识库' },
  { key: 'kg' as const, label: '知识图谱' },
]
type TabKey = (typeof TABS)[number]['key']
type KbChunk = { chunk_id: string; content: string; doc_title?: string; score?: number; kp_codes?: string[] }
type KgNode = { code: string; name: string; parent_code?: string | null; grade?: string | null }
type Dep = { kp_code: string; kp_name?: string | null }

const tab = ref<TabKey>('textbook')
const books = ref<V3TextbookSource[]>([])
const sections = ref<V3TextbookSection[]>([])
const activeBookId = ref('')
const activeSection = ref<V3TextbookSection | null>(null)
const sectionQuery = ref('')
const booksLoading = ref(false)
const sectionsLoading = ref(false)
const booksError = ref('')
const sectionsError = ref('')
const viewLoading = ref(false)
const viewError = ref('')
const view = ref<PrepTextbookView | null>(null)

const kbQuery = ref('')
const kbChunks = ref<KbChunk[]>([])
const kbLoading = ref(false)
const kbError = ref('')

const kgNodes = ref<KgNode[]>([])
const kgQuery = ref('')
const kgLoading = ref(false)
const kgError = ref('')
const selectedNode = ref<KgNode | null>(null)
const deps = ref<Dep[]>([])
const depsLoading = ref(false)
const depsError = ref('')

const activeBook = computed(() => books.value.find((b) => b.source_id === activeBookId.value) || null)
const filteredSections = computed(() => {
  const q = sectionQuery.value.trim().toLowerCase()
  return q ? sections.value.filter((s) => `${s.section_path || ''} ${s.title || ''}`.toLowerCase().includes(q)) : sections.value
})
const filteredKgNodes = computed(() => {
  const q = kgQuery.value.trim().toLowerCase()
  return q ? kgNodes.value.filter((n) => `${n.name} ${n.code}`.toLowerCase().includes(q)) : kgNodes.value
})
const viewText = computed(() => view.value?.text?.trim() || '')
const sectionLocator = computed(() => {
  if (!activeBookId.value || !activeSection.value) return '教材'
  return `${activeBook.value?.book_name || '教材'} · ${activeSection.value.title || activeSection.value.section_path}`
})
const sectionQuoteText = computed(() => {
  if (viewText.value) return viewText.value.slice(0, 280)
  return activeSection.value ? `${activeBook.value?.book_name || '教材'} · ${activeSection.value.title || activeSection.value.section_path}` : '教材章节'
})

async function loadBooks() {
  booksLoading.value = true
  booksError.value = ''
  try {
    const r = await v3Api.catalog.textbooks()
    books.value = r.data.items || []
    if (!activeBookId.value || !books.value.some((b) => b.source_id === activeBookId.value)) {
      activeBookId.value = (books.value.reduce((best, b) => (b.section_count > (best?.section_count || 0) ? b : best), books.value[0])?.source_id) || ''
    }
    if (activeBookId.value) await selectBook(activeBookId.value)
  } catch {
    booksError.value = '教材目录暂不可用，请稍后重试。'
  } finally {
    booksLoading.value = false
  }
}

async function selectBook(id: string) {
  activeBookId.value = id
  activeSection.value = null
  view.value = null
  sections.value = []
  sectionsError.value = ''
  sectionsLoading.value = true
  try {
    const r = await v3Api.catalog.textbookSections(id)
    sections.value = r.data.sections || []
    // 浏览态先给出第一节目录 + 原文，避免抽屉下半屏空白；教师仍可点任意章节切换。
    const first = sections.value[0]
    if (first) void openSection(first)
  } catch {
    sectionsError.value = '章节目录暂不可用。'
  } finally {
    sectionsLoading.value = false
  }
}

async function openSection(s: V3TextbookSection) {
  activeSection.value = s
  view.value = null
  viewError.value = ''
  const sessionId = prep.currentSessionId
  if (!sessionId) return
  viewLoading.value = true
  try {
    const ref = `textbook_v2/locator/v1/source/${activeBookId.value}/section/${s.id}`
    view.value = await fetchTextbookView(sessionId, ref)
  } catch {
    viewError.value = '原文暂不可用；可引用章节标题。'
  } finally {
    viewLoading.value = false
  }
}

async function searchKb() {
  const q = kbQuery.value.trim()
  if (!q) return
  kbLoading.value = true
  kbError.value = ''
  try {
    const r = await api.post('/kb/retrieve', { query: q, scope: 'teacher', top_k: 6 })
    kbChunks.value = Array.isArray(r?.chunks) ? r.chunks : []
  } catch {
    kbError.value = '知识库暂不可用，请稍后重试。'
    kbChunks.value = []
  } finally {
    kbLoading.value = false
  }
}

async function loadKg() {
  kgLoading.value = true
  kgError.value = ''
  try {
    const r = await api.get('/student/knowledge-graph')
    kgNodes.value = Array.isArray(r?.nodes) ? r.nodes : []
  } catch {
    kgError.value = '知识图谱暂不可用，请稍后重试。'
  } finally {
    kgLoading.value = false
  }
}

async function selectKgNode(n: KgNode) {
  selectedNode.value = n
  deps.value = []
  depsError.value = ''
  depsLoading.value = true
  try {
    const r = await api.get(`/student/knowledge-graph/nodes/${encodeURIComponent(n.code)}/deps`)
    deps.value = Array.isArray(r?.chain) ? r.chain : []
  } catch {
    depsError.value = '先修链暂不可用。'
  } finally {
    depsLoading.value = false
  }
}

/* 图谱自动选中首条结果：让「先修链」有内容落地；搜索变化后若当前节点被过滤，
   也自动切到新的首条。仍允许教师手动选择其它节点。 */
watch(filteredKgNodes, (nodes) => {
  if (tab.value !== 'kg' || !nodes.length) return
  if (!selectedNode.value || !nodes.some((n) => n.code === selectedNode.value?.code)) {
    void selectKgNode(nodes[0])
  }
})
watch(tab, (t) => {
  if (t === 'kg' && !selectedNode.value && filteredKgNodes.value.length) {
    void selectKgNode(filteredKgNodes.value[0])
  }
})

function quote(text: string, locator: string) {
  const clean = String(text || '').trim()
  if (!clean) return
  window.dispatchEvent(new CustomEvent('pc:insert-citation', { detail: { text: `【${locator}】${clean}` } }))
  emit('close')
}

function switchTab(key: TabKey) {
  tab.value = key
  if (key === 'kg' && !kgNodes.value.length) void loadKg()
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    if (!books.value.length) void loadBooks()
    if (tab.value === 'kg' && !kgNodes.value.length) void loadKg()
  },
  { immediate: true },
)
</script>

<style scoped>
.pc-lib__scrim { position: fixed; inset: 0; z-index: 120; background: rgba(15, 23, 42, .28); backdrop-filter: blur(3px); }
.pc-lib { position: absolute; top: 0; right: 0; bottom: 0; width: min(520px, 94vw); display: flex; flex-direction: column; background: var(--pc-panel, #fff); border-left: 1px solid var(--pc-line, #e2e8f0); box-shadow: -18px 0 60px rgba(15, 23, 42, .16); font-family: var(--pc-font); }
.pc-lib__head { display: flex; justify-content: space-between; gap: 14px; padding: 20px 20px 14px; border-bottom: 1px solid var(--pc-line); }
.pc-lib__eyebrow { color: var(--pc-primary); font-size: 11px; font-weight: 700; letter-spacing: .5px; }
.pc-lib__head h2 { margin: 5px 0 4px; color: var(--pc-text); font-size: 19px; }
.pc-lib__head p { margin: 0; color: var(--pc-text-muted); font-size: 12px; line-height: 1.5; }
.pc-lib__close { width: 30px; height: 30px; flex: none; border: 1px solid var(--pc-line); border-radius: 9px; background: var(--pc-panel); color: var(--pc-text-muted); font-size: 20px; line-height: 1; cursor: pointer; }
.pc-lib__tabs { display: flex; gap: 4px; padding: 10px 16px 0; border-bottom: 1px solid var(--pc-line); }
.pc-lib__tab { height: 34px; padding: 0 14px; border: 0; border-bottom: 2px solid transparent; background: transparent; color: var(--pc-text-muted); font: inherit; font-size: 13px; cursor: pointer; }
.pc-lib__tab.is-active { border-color: var(--pc-primary); color: var(--pc-primary); font-weight: 700; }
.pc-lib__body { flex: 1; min-height: 0; overflow: auto; padding: 12px 16px 16px; }
.pc-lib__split { display: grid; grid-template-columns: 170px minmax(0, 1fr); gap: 10px; min-height: 260px; }
.pc-lib__books { max-height: 260px; overflow: auto; padding-right: 4px; border-right: 1px solid var(--pc-line); }
.pc-lib__book { display: block; width: 100%; padding: 8px 9px; margin-bottom: 4px; border: 1px solid transparent; border-radius: 9px; background: transparent; text-align: left; color: var(--pc-text-2); font: inherit; cursor: pointer; }
.pc-lib__book:hover, .pc-lib__book.is-active { border-color: var(--pc-primary-ring); background: var(--pc-primary-soft); }
.pc-lib__book b { display: block; font-size: 11.5px; line-height: 1.4; }
.pc-lib__book small { display: block; margin-top: 2px; color: var(--pc-text-faint); font-size: 10px; }
.pc-lib__sections { min-width: 0; max-height: 260px; overflow: auto; }
.pc-lib__search { width: 100%; height: 32px; padding: 0 10px; border: 1px solid var(--pc-line); border-radius: 9px; color: var(--pc-text); font: inherit; font-size: 12px; outline: none; }
.pc-lib__search:focus { border-color: var(--pc-primary-ring); }
.pc-lib__section { display: flex; justify-content: space-between; gap: 8px; width: 100%; padding: 8px 6px; border: 0; border-bottom: 1px solid var(--pc-line); background: transparent; color: var(--pc-text-2); text-align: left; font: inherit; font-size: 12px; cursor: pointer; }
.pc-lib__section:hover, .pc-lib__section.is-active { color: var(--pc-primary); background: var(--pc-primary-softer); }
.pc-lib__section-go { flex: none; color: var(--pc-primary); font-size: 11px; }
.pc-lib__viewer { margin-top: 14px; padding: 12px; border: 1px solid var(--pc-line); border-radius: 12px; background: var(--pc-section-bg); }
.pc-lib__viewer-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--pc-text); font-size: 12px; }
.pc-lib__viewer-head span { color: var(--pc-text-faint); }
.pc-lib__text { margin-top: 10px; max-height: 260px; overflow: auto; color: var(--pc-text-2); font-size: 12.5px; line-height: 1.7; white-space: pre-wrap; }
.pc-lib__quote { margin-left: auto; height: 27px; padding: 0 10px; border: 1px solid var(--pc-primary-ring); border-radius: 999px; background: var(--pc-panel); color: var(--pc-primary); font: inherit; font-size: 11.5px; cursor: pointer; }
.pc-lib__searchrow { display: flex; gap: 8px; margin-bottom: 10px; }
.pc-lib__searchrow .pc-lib__search { flex: 1; }
.pc-lib__primary, .pc-lib__ghost { height: 32px; flex: none; padding: 0 12px; border-radius: 9px; font: inherit; font-size: 12px; cursor: pointer; }
.pc-lib__primary { border: 0; background: var(--pc-primary); color: #fff; }
.pc-lib__primary:disabled { opacity: .5; cursor: not-allowed; }
.pc-lib__ghost { border: 1px solid var(--pc-line); background: var(--pc-panel); color: var(--pc-text-2); }
.pc-lib__results { display: flex; flex-direction: column; gap: 8px; }
.pc-lib__result { padding: 10px 12px; border: 1px solid var(--pc-line); border-radius: 12px; background: var(--pc-panel); }
.pc-lib__result-head { display: flex; justify-content: space-between; gap: 8px; color: var(--pc-text); font-size: 12px; }
.pc-lib__result-head span { color: var(--pc-text-faint); }
.pc-lib__result p { margin: 7px 0; max-height: 130px; overflow: auto; color: var(--pc-text-muted); font-size: 12px; line-height: 1.6; white-space: pre-wrap; }
.pc-lib__result-actions { text-align: right; }
.pc-lib__result-actions button { height: 26px; padding: 0 10px; border: 1px solid var(--pc-primary-ring); border-radius: 999px; background: var(--pc-panel); color: var(--pc-primary); font: inherit; font-size: 11.5px; cursor: pointer; }
.pc-lib__kg { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; min-height: 280px; }
.pc-lib__kg-list { max-height: 360px; overflow: auto; border-right: 1px solid var(--pc-line); padding-right: 6px; }
.pc-lib__kg-node { display: flex; flex-direction: column; gap: 2px; width: 100%; padding: 7px 8px; border: 0; border-bottom: 1px solid var(--pc-line); background: transparent; text-align: left; color: var(--pc-text-2); font: inherit; font-size: 12px; cursor: pointer; }
.pc-lib__kg-node:hover, .pc-lib__kg-node.is-active { background: var(--pc-primary-softer); color: var(--pc-primary); }
.pc-lib__kg-node small { color: var(--pc-text-faint); font-size: 10px; }
.pc-lib__kg-detail { min-width: 0; display: flex; flex-direction: column; gap: 6px; }
.pc-lib__kg-detail b { color: var(--pc-text); font-size: 13px; }
.pc-lib__kg-detail small { color: var(--pc-text-faint); font-size: 11px; }
.pc-lib__deps { margin: 6px 0 0; padding-left: 18px; color: var(--pc-text-muted); font-size: 12px; line-height: 1.7; }
.pc-lib__hint { padding: 14px 6px; color: var(--pc-text-muted); font-size: 12px; text-align: center; }
.pc-lib__hint.is-error { color: var(--pc-danger); }
.pc-lib__foot { padding: 9px 16px 12px; border-top: 1px solid var(--pc-line); color: var(--pc-text-faint); font-size: 11px; }
@media (max-width: 620px) { .pc-lib { width: 100vw; } .pc-lib__split, .pc-lib__kg { grid-template-columns: 1fr; } .pc-lib__books, .pc-lib__sections, .pc-lib__kg-list { max-height: 180px; border-right: 0; } }
</style>
