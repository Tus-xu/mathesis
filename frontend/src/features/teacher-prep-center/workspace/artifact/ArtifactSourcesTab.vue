<script setup lang="ts">
/**
 * 教材依据页签（S2）：直接渲染工作区快照的真实 evidence（ref / kind / title / snippet）
 * 与 `artifact.context.source/section` 锚点。
 *
 * - 不复制 TextbookEvidencePanel 的独立取数逻辑（不新开请求、不下载切片）；
 * - 无命中时只显示「尚未匹配教材依据」+ 原因，绝不伪造 chunk_id / 页码 / citation。
 */
import { computed, ref } from 'vue'
import { usePrepSessionStore } from '@/features/teacher-prep-center/stores/prepSession'
import { cleanInlineSlice } from '@/features/teacher-prep-center/math/sliceMarkdown'
import KatexText from '@/features/teacher-prep-center/math/KatexText.vue'
import ArtifactEmpty from './ArtifactEmpty.vue'

const store = usePrepSessionStore()

const context = computed(() => store.current?.artifact.context ?? null)
const sourceTitle = computed(() => String(context.value?.source?.title ?? '').trim())
const sectionTitle = computed(() => String(context.value?.section?.title ?? '').trim())

const items = computed(() =>
  (store.current?.evidence ?? []).filter(
    (e) => !!e && !!(String(e.ref ?? '').trim() || String(e.title ?? '').trim() || String(e.snippet ?? '').trim()),
  ),
)

/** 内部 kind → 教师可读标签（不把英文枚举直接暴露）。 */
const KIND_LABELS: Record<string, string> = {
  concepts: '概念',
  inquiries: '探究',
  theorems: '定理',
  examples: '例题',
  definitions: '定义',
  exercises: '练习',
  notes: '说明',
  thinking: '思考',
}
function kindLabel(kind: unknown): string {
  const raw = String(kind ?? '').trim()
  return KIND_LABELS[raw] || (raw ? '教材要点' : '')
}

/** 切片正文清洗：math 段交给 KaTeX，文本段去掉 ##/$/rac 等源码。 */
function displayText(text: unknown): string {
  return cleanInlineSlice(String(text ?? ''))
}
function displaySnippet(item: { title?: string | null; snippet?: string | null }): string {
  const snippet = displayText(item.snippet)
  const title = displayText(item.title).replace(/[\s:：]+$/, '')
  if (title && snippet.startsWith(title)) {
    return snippet.slice(title.length).replace(/^[\s:：]+/, '')
  }
  return snippet
}
const expandedRefs = ref<Set<string>>(new Set())
function toggleRef(key: string): void {
  const next = new Set(expandedRefs.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedRefs.value = next
}

const emptyDescription = computed(() =>
  context.value
    ? '本次备课还没有命中教材切片；可继续对话调整章节与范围，命中后会在这里列出真实出处。'
    : '教材定位完成后，这里会展示命中的教材切片与出处。',
)
</script>

<template>
  <section class="pc-at-sources" data-testid="artifact-sources-tab">
    <template v-if="items.length">
      <header v-if="sourceTitle || sectionTitle" class="pc-at-sources__head" data-testid="source-head">
        <p v-if="sourceTitle" class="pc-at-sources__book">{{ sourceTitle }}</p>
        <p v-if="sectionTitle" class="pc-at-sources__section">{{ sectionTitle }}</p>
      </header>

      <ul class="pc-at-sources__list">
        <li
          v-for="(item, i) in items"
          :key="`${item.ref}-${i}`"
          class="pc-at-sources__item"
          data-testid="source-evidence-item"
        >
          <div class="pc-at-sources__meta">
            <span v-if="kindLabel(item.kind)" class="pc-at-sources__kind">{{ kindLabel(item.kind) }}</span>
            <button
              type="button"
              class="pc-at-sources__ref-toggle"
              :aria-expanded="expandedRefs.has(`${item.ref}-${i}`)"
              @click="toggleRef(`${item.ref}-${i}`)"
            >
              {{ expandedRefs.has(`${item.ref}-${i}`) ? '收起出处' : '查看出处' }}
            </button>
          </div>
          <p v-if="item.ref && expandedRefs.has(`${item.ref}-${i}`)" class="pc-at-sources__ref">{{ item.ref }}</p>
          <p v-if="displayText(item.title)" class="pc-at-sources__title"><KatexText :text="displayText(item.title)" /></p>
          <p v-if="displaySnippet(item)" class="pc-at-sources__snippet"><KatexText :text="displaySnippet(item)" /></p>
        </li>
      </ul>
    </template>

    <ArtifactEmpty
      v-else
      title="尚未匹配教材依据"
      :description="emptyDescription"
    />
  </section>
</template>

<style scoped>
.pc-at-sources {
  min-height: 100%;
  font-family: var(--pc-font);
  color: var(--pc-studio-text, #14213a);
}
.pc-at-sources__head {
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: var(--pc-studio-bg, #f4f7fa);
}
.pc-at-sources__book {
  margin: 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-at-sources__section {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--pc-studio-muted, #8796ad);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-at-sources__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pc-at-sources__item {
  padding: 8px 10px;
  border: 1px solid var(--pc-studio-line, #e1e8f1);
  border-radius: var(--pc-studio-radius-sm, 10px);
  background: var(--pc-studio-surface, #fff);
}
.pc-at-sources__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.pc-at-sources__kind {
  flex: none;
  padding: 0 7px;
  border-radius: var(--pc-studio-radius-pill, 999px);
  background: var(--pc-studio-accent-soft, #eeeefe);
  color: var(--pc-studio-accent, #5041e8);
  font-size: 10.5px;
  line-height: 17px;
}
.pc-at-sources__ref-toggle {
  border: 0;
  background: none;
  padding: 0;
  font-size: 11px;
  color: var(--pc-studio-blue, #2463eb);
  cursor: pointer;
  text-decoration: underline;
}
.pc-at-sources__ref {
  margin: 5px 0 0;
  font-size: 11px;
  color: var(--pc-studio-muted, #8796ad);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  word-break: break-all;
  line-height: 1.5;
}
.pc-at-sources__title {
  margin: 4px 0 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.5;
}
.pc-at-sources__snippet {
  margin: 3px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--pc-studio-text, #14213a);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
</style>
