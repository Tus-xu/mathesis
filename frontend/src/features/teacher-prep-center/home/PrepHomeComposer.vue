<template>
  <div class="pc-home-composer" :class="{ 'is-error': !!error }">
    <div class="pc-home-composer__meta">
      <div v-if="classes.length" class="pc-home__nl-class">
        <button
          type="button"
          class="pc-home__class-btn"
          :aria-expanded="classMenuOpen"
          aria-haspopup="listbox"
          aria-label="选择班级"
          @click="classMenuOpen = !classMenuOpen"
        >
          <span class="pc-home__class-name">{{ selectedClassLabel }}</span>
          <svg viewBox="0 0 12 12" aria-hidden="true">
            <path d="M2.6 4.6 6 8l3.4-3.4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
        <div v-if="classMenuOpen" class="pc-home__class-backdrop" @click="classMenuOpen = false"></div>
        <div v-if="classMenuOpen" class="pc-home__class-menu" role="listbox">
          <button
            v-for="c in classes"
            :key="c.class_id"
            type="button"
            role="option"
            :aria-selected="c.class_id === classId"
            class="pc-home__class-item"
            :class="{ 'is-active': c.class_id === classId }"
            @click="pickClass(c.class_id)"
          >
            {{ classLabelOf(c) }}
          </button>
        </div>
      </div>
      <span class="pc-home-composer__scope">整节课 · AI 会先确认教学大纲</span>
    </div>

    <div v-if="attachments.length" class="pc-home-composer__attachments">
      <span
        v-for="a in attachments"
        :key="a.id"
        class="pc-home-composer__attach-chip"
        :class="`is-${a.status}`"
        :title="a.error || a.name"
      >
        <span class="pc-home-composer__attach-name">{{ a.name }}</span>
        <span v-if="a.status === 'uploading'" class="pc-home-composer__attach-state">上传中</span>
        <span v-else-if="a.status === 'failed'" class="pc-home-composer__attach-state">{{ a.error }}</span>
        <button type="button" aria-label="移除附件" @click="removeAttachment(a.id)">×</button>
      </span>
    </div>

    <div class="pc-home-composer__box">
      <textarea
        ref="inputEl"
        :value="modelValue"
        class="pc-home__nl-input"
        rows="1"
        :placeholder="placeholder"
        aria-label="描述你今天想准备的课"
        :disabled="disabled"
        @input="onInput"
        @keydown.enter.exact.prevent="submit"
      />
      <div class="pc-home-composer__actions">
        <button type="button" class="pc-home-composer__attach-btn" title="上传图片（PNG/JPEG/WebP，≤20MB）" aria-label="上传图片" @click="fileEl?.click()">
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8.2 10.8 13.3 5.7a2.6 2.6 0 0 1 3.7 3.7l-6.6 6.6a4.2 4.2 0 0 1-6-6l6.2-6.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
        <input ref="fileEl" type="file" hidden multiple accept="image/png,image/jpeg,image/webp" @change="pickFiles" />
        <span class="pc-home-composer__hint">Enter 发送 · Shift+Enter 换行</span>
        <button
          type="button"
          class="pc-home__nl-send"
          :disabled="!canSend"
          aria-label="发送给 AI 开始备课"
          @click="submit"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="M3.2 10.2 16.8 3.6 11.4 16.4 9.2 10.8 3.2 10.2Z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
          </svg>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { uploadFile } from '@/api/teacherV3Upload'
import { HOME } from '@/features/teacher-prep-center/copy/prepCopy'
import type { V3ClassInfo } from '@/types/teacherV3'

const props = withDefaults(
  defineProps<{
    modelValue: string
    classId: string | null
    classes: V3ClassInfo[]
    disabled?: boolean
    error?: string | null
    placeholder?: string
  }>(),
  { disabled: false, error: null, placeholder: HOME.placeholder },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'update:classId', value: string | null): void
  (e: 'submit', payload: { attachments: HomeAttachmentDescriptor[] }): void
}>()

interface HomeAttachment {
  id: string
  key?: string
  name: string
  size: number
  content_type: string
  status: 'uploading' | 'ready' | 'failed'
  error?: string
}
interface HomeAttachmentDescriptor {
  key: string
  name?: string
  content_type?: string
  size?: number
}

const inputEl = ref<HTMLTextAreaElement | null>(null)
const fileEl = ref<HTMLInputElement | null>(null)
const classMenuOpen = ref(false)
const attachments = ref<HomeAttachment[]>([])
const text = computed(() => props.modelValue.trim())
const uploading = computed(() => attachments.value.some((a) => a.status === 'uploading'))
const canSend = computed(() => !!text.value && !props.disabled && !uploading.value)

function classLabelOf(c: V3ClassInfo): string {
  return (c.name ?? '').trim() || c.class_id
}
const selectedClassLabel = computed(() => {
  const c = props.classes.find((x) => x.class_id === props.classId)
  return c ? classLabelOf(c) : ''
})

function pickClass(id: string) {
  emit('update:classId', id)
  classMenuOpen.value = false
}

function onInput(e: Event) {
  const el = e.target as HTMLTextAreaElement
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 160)}px`
  emit('update:modelValue', el.value)
}

function submit() {
  if (!canSend.value) return
  const ready = attachments.value
    .filter((a) => a.status === 'ready' && a.key)
    .map((a) => ({ key: a.key as string, name: a.name, content_type: a.content_type, size: a.size }))
  emit('submit', { attachments: ready })
}

const IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp'])
function pickFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || [])
  ;(e.target as HTMLInputElement).value = ''
  for (const file of files) void addFile(file)
}

async function addFile(file: File) {
  if (attachments.value.length >= 4) return
  if (!IMAGE_TYPES.has(file.type)) {
    attachments.value.push({ id: `a-${Date.now()}-${attachments.value.length}`, name: file.name, size: file.size, content_type: file.type, status: 'failed', error: '仅支持 PNG/JPEG/WebP 图片' })
    return
  }
  if (file.size > 20 * 1024 * 1024) {
    attachments.value.push({ id: `a-${Date.now()}-${attachments.value.length}`, name: file.name, size: file.size, content_type: file.type, status: 'failed', error: '图片超过 20MB' })
    return
  }
  const item: HomeAttachment = { id: `a-${Date.now()}-${attachments.value.length}`, name: file.name, size: file.size, content_type: file.type, status: 'uploading' }
  attachments.value.push(item)
  try {
    const handle = await uploadFile(file)
    item.key = handle.key
    item.status = 'ready'
  } catch {
    item.status = 'failed'
    item.error = '上传失败，请重试'
  }
}

function removeAttachment(id: string) {
  attachments.value = attachments.value.filter((a) => a.id !== id)
}

function clearAttachments() {
  attachments.value = []
}

function focus() {
  void nextTick(() => inputEl.value?.focus())
}

defineExpose({ focus, clearAttachments })
</script>

<style scoped>
.pc-home-composer {
  width: min(860px, 100%);
  margin: 0 auto;
  padding: 12px 14px 10px;
  border: 1px solid var(--pc-line);
  border-radius: 18px;
  background: var(--pc-panel);
  box-shadow: var(--pc-shadow-float);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.pc-home-composer:focus-within {
  border-color: var(--pc-primary-ring);
  box-shadow: 0 12px 36px rgba(79, 70, 229, 0.12);
}
.pc-home-composer.is-error {
  border-color: var(--pc-danger);
}
.pc-home-composer__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 26px;
}
.pc-home-composer__scope {
  color: var(--pc-text-faint);
  font-size: 12px;
}
.pc-home__nl-class {
  position: relative;
}
.pc-home__class-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border: 1px solid var(--pc-line);
  border-radius: 999px;
  background: var(--pc-primary-softer);
  color: var(--pc-primary);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.pc-home__class-btn svg {
  width: 12px;
  height: 12px;
}
.pc-home__class-backdrop {
  position: fixed;
  inset: 0;
  z-index: 30;
}
.pc-home__class-menu {
  position: absolute;
  left: 0;
  bottom: 34px;
  z-index: 31;
  min-width: 150px;
  padding: 6px;
  border: 1px solid var(--pc-line);
  border-radius: 12px;
  background: var(--pc-panel);
  box-shadow: var(--pc-shadow-float);
}
.pc-home__class-item {
  display: block;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--pc-text-2);
  text-align: left;
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.pc-home__class-item:hover,
.pc-home__class-item.is-active {
  background: var(--pc-primary-soft);
  color: var(--pc-primary);
}
.pc-home-composer__attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 0 2px;
}
.pc-home-composer__attach-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 240px;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--pc-line);
  border-radius: 999px;
  background: var(--pc-primary-softer);
  color: var(--pc-text-2);
  font-size: 11.5px;
}
.pc-home-composer__attach-chip.is-failed { border-color: var(--pc-danger); color: var(--pc-danger); }
.pc-home-composer__attach-chip.is-uploading { opacity: .7; }
.pc-home-composer__attach-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pc-home-composer__attach-state { color: var(--pc-text-faint); white-space: nowrap; }
.pc-home-composer__attach-chip button { border: 0; background: transparent; color: inherit; cursor: pointer; font-size: 14px; line-height: 1; }
.pc-home-composer__attach-btn {
  display: inline-grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border: 1px solid var(--pc-line);
  border-radius: 9px;
  background: var(--pc-panel);
  color: var(--pc-text-muted);
  cursor: pointer;
}
.pc-home-composer__attach-btn:hover { border-color: var(--pc-primary-ring); color: var(--pc-primary); }
.pc-home-composer__attach-btn svg { width: 17px; height: 17px; }
.pc-home-composer__box {
  display: flex;
  align-items: flex-end;
  gap: 10px;
}
.pc-home__nl-input {
  flex: 1;
  min-height: 52px;
  max-height: 160px;
  padding: 8px 4px;
  border: 0;
  outline: 0;
  resize: none;
  background: transparent;
  color: var(--pc-text);
  font: inherit;
  font-size: 15px;
  line-height: 1.65;
}
.pc-home__nl-input::placeholder {
  color: var(--pc-text-faint);
}
.pc-home-composer__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
  padding-bottom: 4px;
}
.pc-home-composer__hint {
  color: var(--pc-text-faint);
  font-size: 11px;
  white-space: nowrap;
}
.pc-home__nl-send {
  display: inline-grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border: 0;
  border-radius: 999px;
  background: linear-gradient(135deg, #4f46e5, #7c3aed 55%, #06b6d4);
  color: #fff;
  cursor: pointer;
  box-shadow: 0 8px 20px -10px rgba(79, 70, 229, 0.65);
}
.pc-home__nl-send:disabled {
  background: var(--pc-line);
  color: var(--pc-text-faint);
  box-shadow: none;
  cursor: not-allowed;
}
.pc-home__nl-send svg {
  width: 18px;
  height: 18px;
}
@media (max-width: 720px) {
  .pc-home-composer__hint {
    display: none;
  }
}
</style>
