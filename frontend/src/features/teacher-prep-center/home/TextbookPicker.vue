<template>
  <Teleport to="body">
    <div v-if="open" class="pc-picker__scrim" @click.self="emit('close')">
      <section class="pc-picker" role="dialog" aria-modal="true" aria-label="从教材开始">
        <header class="pc-picker__head">
          <div>
            <h2>从教材开始</h2>
            <p>选择授权教材与章节，AI 会带着知识点与先修路径进入备课</p>
          </div>
          <button type="button" class="pc-picker__close" aria-label="关闭" @click="emit('close')">×</button>
        </header>

        <div class="pc-picker__body">
          <aside class="pc-picker__books">
            <div v-if="booksLoading" class="pc-picker__hint">正在读取教材目录…</div>
            <div v-else-if="booksError" class="pc-picker__error">
              {{ booksError }}
              <button type="button" @click="loadBooks">重试</button>
            </div>
            <button
              v-for="b in books"
              :key="b.source_id"
              type="button"
              class="pc-picker__book"
              :class="{ 'is-active': b.source_id === activeBookId }"
              @click="selectBook(b.source_id)"
            >
              <span class="pc-picker__book-icon">书</span>
              <span>
                <b>{{ b.book_name }}</b>
                <small>{{ b.volume || '' }} · {{ b.section_count }} 节</small>
              </span>
            </button>
            <div v-if="!booksLoading && !booksError && !books.length" class="pc-picker__hint">
              当前账号没有可见的授权教材
            </div>
          </aside>

          <section class="pc-picker__sections">
            <div class="pc-picker__toolbar">
              <input v-model="query" class="pc-picker__search" placeholder="搜索章节，如 5.4.1 正弦函数" />
              <span class="pc-picker__count">{{ filteredSections.length }} 节</span>
            </div>
            <div v-if="sectionsLoading" class="pc-picker__hint">正在读取章节目录…</div>
            <div v-else-if="sectionsError" class="pc-picker__error">{{ sectionsError }}</div>
            <div v-else-if="!filteredSections.length" class="pc-picker__hint">没有匹配章节</div>
            <button
              v-for="s in filteredSections"
              :key="s.id"
              type="button"
              class="pc-picker__section"
              :style="{ paddingLeft: `${12 + Math.max(0, (s.level || 1) - 1) * 16}px` }"
              @click="pick(s)"
            >
              <span class="pc-picker__section-title">{{ s.title || s.section_path }}</span>
              <span class="pc-picker__section-go">选择 →</span>
            </button>
          </section>
        </div>

        <footer class="pc-picker__foot">
          <span>选择后会创建真实备课会话，并把教材章节作为结构化 selection 传入。</span>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { v3Api, type V3TextbookSection, type V3TextbookSource } from '@/api/teacherV3'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'pick', value: { textbookId: string; textbookTitle: string; sectionId: string; sectionTitle: string }): void
}>()

const books = ref<V3TextbookSource[]>([])
const sections = ref<V3TextbookSection[]>([])
const activeBookId = ref('')
const query = ref('')
const booksLoading = ref(false)
const sectionsLoading = ref(false)
const booksError = ref('')
const sectionsError = ref('')

const activeBook = computed(() => books.value.find((b) => b.source_id === activeBookId.value) || null)
const filteredSections = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return sections.value
  return sections.value.filter((s) => `${s.section_path || ''} ${s.title || ''}`.toLowerCase().includes(q))
})

async function loadBooks() {
  booksLoading.value = true
  booksError.value = ''
  try {
    const data = await v3Api.catalog.textbooks()
    books.value = Array.isArray(data.data.items) ? data.data.items : []
    if (!activeBookId.value || !books.value.some((b) => b.source_id === activeBookId.value)) {
      activeBookId.value = (books.value.reduce((best, b) => (b.section_count > (best?.section_count || 0) ? b : best), books.value[0])?.source_id) || ''
    }
    if (activeBookId.value) await selectBook(activeBookId.value)
  } catch {
    booksError.value = '教材目录暂时不可用，请稍后重试。'
  } finally {
    booksLoading.value = false
  }
}

async function selectBook(id: string) {
  activeBookId.value = id
  sections.value = []
  sectionsError.value = ''
  query.value = ''
  if (!id) return
  sectionsLoading.value = true
  try {
    const data = await v3Api.catalog.textbookSections(id)
    sections.value = Array.isArray(data.data.sections) ? data.data.sections : []
  } catch {
    sectionsError.value = '章节目录暂时不可用，请稍后重试。'
  } finally {
    sectionsLoading.value = false
  }
}

function pick(s: V3TextbookSection) {
  emit('pick', {
    textbookId: activeBookId.value,
    textbookTitle: activeBook.value?.book_name || '教材',
    sectionId: s.id,
    sectionTitle: s.title || s.section_path || '未命名章节',
  })
}

watch(
  () => props.open,
  (open) => {
    if (open && !books.value.length) void loadBooks()
  },
  { immediate: true },
)
</script>

<style scoped>
.pc-picker__scrim {
  position: fixed;
  inset: 0;
  z-index: 120;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(15, 23, 42, 0.32);
  backdrop-filter: blur(3px);
}
.pc-picker {
  width: min(880px, 94vw);
  max-height: min(680px, 86vh);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--pc-line);
  border-radius: 22px;
  background: var(--pc-panel);
  box-shadow: 0 30px 80px rgba(15, 23, 42, 0.22);
  font-family: var(--pc-font);
}
.pc-picker__head { display: flex; justify-content: space-between; gap: 18px; padding: 20px 22px 16px; border-bottom: 1px solid var(--pc-line); }
.pc-picker__head h2 { margin: 0; color: var(--pc-text); font-size: 20px; }
.pc-picker__head p { margin: 5px 0 0; color: var(--pc-text-muted); font-size: 12.5px; }
.pc-picker__close { width: 32px; height: 32px; border: 1px solid var(--pc-line); border-radius: 10px; background: var(--pc-panel); color: var(--pc-text-muted); font-size: 20px; line-height: 1; cursor: pointer; }
.pc-picker__body { display: grid; grid-template-columns: 230px minmax(0, 1fr); min-height: 0; flex: 1; }
.pc-picker__books { padding: 12px; border-right: 1px solid var(--pc-line); overflow: auto; background: var(--pc-section-bg); }
.pc-picker__book { display: flex; width: 100%; gap: 9px; padding: 10px; margin-bottom: 6px; border: 1px solid transparent; border-radius: 12px; background: transparent; text-align: left; color: var(--pc-text-2); font: inherit; cursor: pointer; }
.pc-picker__book:hover, .pc-picker__book.is-active { border-color: var(--pc-primary-ring); background: var(--pc-panel); }
.pc-picker__book-icon { display: grid; place-items: center; width: 28px; height: 34px; flex: none; border-radius: 5px; background: var(--pc-primary-soft); color: var(--pc-primary); font-size: 11px; }
.pc-picker__book b { display: block; font-size: 12.5px; line-height: 1.4; }
.pc-picker__book small { display: block; margin-top: 3px; color: var(--pc-text-faint); font-size: 11px; }
.pc-picker__sections { min-width: 0; padding: 12px 14px 16px; overflow: auto; }
.pc-picker__toolbar { position: sticky; top: 0; z-index: 1; display: flex; align-items: center; gap: 10px; padding-bottom: 10px; background: var(--pc-panel); }
.pc-picker__search { flex: 1; height: 34px; padding: 0 12px; border: 1px solid var(--pc-line); border-radius: 10px; color: var(--pc-text); font: inherit; font-size: 13px; outline: none; }
.pc-picker__search:focus { border-color: var(--pc-primary-ring); }
.pc-picker__count { color: var(--pc-text-faint); font-size: 11.5px; white-space: nowrap; }
.pc-picker__section { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; min-height: 42px; padding: 8px 10px; border: 0; border-bottom: 1px solid var(--pc-line); background: transparent; color: var(--pc-text-2); text-align: left; font: inherit; font-size: 13px; cursor: pointer; }
.pc-picker__section:hover { background: var(--pc-primary-softer); color: var(--pc-primary); }
.pc-picker__section-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pc-picker__section-go { flex: none; color: var(--pc-primary); font-size: 11.5px; }
.pc-picker__hint, .pc-picker__error { padding: 18px 10px; color: var(--pc-text-muted); font-size: 12.5px; text-align: center; }
.pc-picker__error { color: var(--pc-danger); }
.pc-picker__error button { margin-left: 8px; border: 1px solid var(--pc-line); border-radius: 8px; background: var(--pc-panel); cursor: pointer; }
.pc-picker__foot { padding: 10px 22px 14px; border-top: 1px solid var(--pc-line); color: var(--pc-text-faint); font-size: 11.5px; }
@media (max-width: 720px) {
  .pc-picker__scrim { padding: 10px; }
  .pc-picker__body { grid-template-columns: 1fr; }
  .pc-picker__books { max-height: 180px; border-right: 0; border-bottom: 1px solid var(--pc-line); }
}
</style>
