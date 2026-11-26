<template>
  <!-- T04c：来源撤权投影（T09/T10 预留）。后端 locator 不可用时只展示诚实降级，
       不渲染标题/摘录/外链，也不提供展开入口。 -->
  <div v-if="unavailable" class="src-card src-card--unavailable" role="status">
    <div class="src-head">
      <span class="src-idx">【{{ c.n }}】</span>
      <span class="src-unavailable">来源当前不可用</span>
    </div>
  </div>
  <!-- 无标题（且无 source 可作标题）不渲染入口，避免“未命名资料/未知来源”空壳 -->
  <div v-else-if="displayTitle" class="src-card" :class="{ open }" @click="$emit('toggle')">
    <div class="src-head">
      <span class="src-idx">【{{ c.n }}】</span>
      <span v-if="c.kind" class="src-kind">{{ c.kind }}</span>
      <span class="src-title">{{ displayTitle }}</span>
      <span v-if="c.url" class="src-open" :title="c.url" @click.stop="openUrl(c.url)">↗</span>
    </div>
    <div v-if="open" class="src-body">
      <div v-if="c.snippet" class="src-snippet">{{ c.snippet }}</div>
      <div v-if="c.url" class="src-meta"><b>链接：</b><a :href="c.url" target="_blank" rel="noopener noreferrer">{{ c.url }}</a></div>
      <div v-if="c.retrieved_at" class="src-meta"><b>检索时间：</b>{{ fmtTime(c.retrieved_at) }}</div>
      <div v-if="c.source" class="src-meta"><b>来源：</b>{{ c.source }}</div>
      <div v-if="c.loc" class="src-meta"><b>位置：</b>{{ c.loc }}</div>
      <div v-if="c.chunk_id" class="src-meta chunk"><b>切片：</b>{{ c.chunk_id }}</div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { fmtTime } from './messageModel'

const props = defineProps({
  c: { type: Object, required: true },
  open: { type: Boolean, default: false },
})
defineEmits(['toggle'])

/** 引用来源是否被撤权/定位失败（未来由 T09/T10 投影下发）。 */
const unavailable = computed(() =>
  props.c?.unavailable === true || props.c?.locator_status === 'unavailable'
)
/** 标题优先，旧 citation 的 source 作为兼容标题；两者皆空则不渲染入口。 */
const displayTitle = computed(() =>
  String(props.c?.title || '').trim() || String(props.c?.source || '').trim()
)

function openUrl(url) {
  try {
    const u = new URL(url)
    if (u.protocol === 'http:' || u.protocol === 'https:') {
      window.open(url, '_blank', 'noopener,noreferrer')
    }
  } catch {
    /* 非法 URL 静默忽略 */
  }
}
</script>

<style scoped>
.src-card {
  font-size: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--bg-white); cursor: pointer; transition: all 0.15s;
  max-width: 320px; min-width: 200px;
}
.src-card:hover { border-color: var(--primary-border); }
.src-head {
  display: flex; align-items: center; gap: 6px; padding: 6px 10px;
  color: var(--primary); white-space: nowrap; overflow: hidden;
}
.src-idx { flex: none; }
.src-kind {
  flex: none; padding: 1px 6px; border-radius: 999px;
  background: var(--primary-bg, rgba(79, 70, 229, 0.08));
  color: var(--primary); font-size: 11px;
}
.src-title { overflow: hidden; text-overflow: ellipsis; }
.src-title.muted { color: var(--text-muted); }
.src-card--unavailable {
  cursor: default; border-style: dashed; background: var(--bg2, #f1f5f9);
}
.src-card--unavailable:hover { border-color: var(--border); }
.src-unavailable { color: var(--text-muted); font-weight: 500; }
.src-open { flex: none; cursor: pointer; color: var(--text-muted); }
.src-open:hover { color: var(--primary); }
.src-body {
  border-top: 1px solid var(--border); padding: 8px 10px;
  display: flex; flex-direction: column; gap: 4px;
}
.src-snippet { color: var(--text-secondary); line-height: 1.6; }
.src-meta { color: var(--text-muted); word-break: break-all; }
.src-meta b { color: var(--text-secondary); font-weight: 500; }
.src-meta a { color: var(--primary); text-decoration: none; }
.src-meta a:hover { text-decoration: underline; }
</style>
