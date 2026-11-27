<template>
  <!-- 引导式解题 v4 §5.2 / §8.1：上下段桥接卡（socratic_bridge）。
       上段已成立结论（claim_id + version + statement）+ 下段目标与依赖状态；
       点“继续第(2)问”消费一次性桥接票，下段首轮必须继承这些已成立结论。 -->
  <div class="soc-bridge" data-soc-bridge="">
    <div class="sbr-kicker">🔗 上一段完成，接着做下一段</div>
    <div class="sbr-route">
      <span class="sbr-seg from">{{ fromLabel }}</span>
      <span class="sbr-arrow" aria-hidden="true">→</span>
      <span class="sbr-seg to">{{ toLabel }}</span>
    </div>

    <div v-if="claimRows.length" class="sbr-section">
      <div class="sbr-label">{{ claimsLabel }}</div>
      <ul class="sbr-claims">
        <li v-for="(c, i) in claimRows" :key="'c' + i" class="sbr-claim">
          <span class="sbr-claim-text"><MarkdownView :text="c.statement" :zoomable="false" /></span>
          <span v-if="c.meta" class="sbr-claim-meta">{{ c.meta }}</span>
        </li>
      </ul>
    </div>

    <div v-if="goalRows.length" class="sbr-section">
      <div class="sbr-label">下段目标</div>
      <div class="sbr-goals">
        <span v-for="(g, i) in goalRows" :key="'g' + i" class="sbr-goal" :class="`is-${g.statusKey}`">
          {{ g.label }}<template v-if="g.statusZh"> · {{ g.statusZh }}</template>
        </span>
      </div>
    </div>

    <div class="sbr-actions">
      <button
        type="button"
        class="sbr-btn"
        data-bridge-action="continue"
        :disabled="sent"
        @click="onContinue"
      >{{ sent ? '正在进入下一段…' : `继续${toLabel}` }}</button>
      <span class="sbr-note">桥接票只消费一次；下段会沿用上面这些结论，不重新读题。</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import MarkdownView from '@/components/MarkdownView.vue'

const props = defineProps({
  /** verified = 未来独立核验；self_consistency = 当前模型自洽口径 */
  verification_level: { type: String, default: '' },
  /** 上段标签，如“第(1)问” */
  from_label: { type: String, default: '' },
  /** 下段标签，如“第(2)问” */
  to_label: { type: String, default: '' },
  /** 上段已成立结论：[{claim_id, version, statement}] 或字符串 */
  claims: { type: Array, default: () => [] },
  /** 下段目标：[{label/title, status}] 或字符串 */
  remaining_goals: { type: Array, default: () => [] },
  /** 一次性桥接票（{id, generation} 或纯 id，原样透传） */
  bridge_ticket: { type: [Object, String], default: null },
})

const emit = defineEmits(['continue'])

const fromLabel = computed(() => String(props.from_label || '').trim() || '上一段')
const toLabel = computed(() => String(props.to_label || '').trim() || '下一段')

const VERIFICATION_ZH = {
  sympy: '符号核验',
  substitution: '代入核验',
  sample: '抽样核验',
  self_consistency: '模型自洽',
  unresolved: '未核验',
}

const claimRows = computed(() => {
  const list = Array.isArray(props.claims) ? props.claims : []
  return list
    .map((item) => {
      if (typeof item === 'string') {
        const statement = item.trim()
        return statement ? { statement, meta: '' } : null
      }
      if (!item || typeof item !== 'object') return null
      const statement = String(item.statement || item.text || item.label || item.claim || '').trim()
      if (!statement) return null
      const verification = String(item.verification || '').trim()
      const meta = [
        item.claim_id ? String(item.claim_id) : '',
        item.version != null ? `v${item.version}` : '',
        VERIFICATION_ZH[verification] || '',
      ].filter(Boolean).join(' · ')
      return { statement, meta }
    })
    .filter(Boolean)
})

const claimsLabel = computed(() => {
  if (props.verification_level === 'verified') return '上段已核验结论'
  const list = Array.isArray(props.claims) ? props.claims : []
  if (list.some((c) => c && typeof c === 'object' && c.verification === 'self_consistency')) {
    return '上段结论（模型自洽）'
  }
  return '上段结论'
})

const STATUS_ZH = { pending: '待完成', done: '已完成', completed: '已完成', blocked: '受阻' }
const goalRows = computed(() => {
  const list = Array.isArray(props.remaining_goals) ? props.remaining_goals : []
  return list
    .map((item) => {
      if (typeof item === 'string') {
        const label = item.trim()
        return label ? { label, status: '', statusKey: 'pending', statusZh: '' } : null
      }
      if (!item || typeof item !== 'object') return null
      const label = String(item.label || item.title || item.name || item.text || '').trim()
      if (!label) return null
      const status = String(item.status || '').trim()
      return {
        label,
        status,
        statusKey: status || 'pending',
        statusZh: STATUS_ZH[status] || '',
      }
    })
    .filter(Boolean)
})

const sent = ref(false)

function ticketId() {
  const t = props.bridge_ticket
  if (!t) return ''
  if (typeof t === 'string') return t
  return String(t.id || t.ticket || '')
}

function onContinue() {
  if (sent.value) return
  sent.value = true
  emit('continue', {
    ticket: ticketId(),
    bridge_ticket: props.bridge_ticket || null,
  })
}
</script>

<style scoped>
.soc-bridge {
  margin-top: 10px;
  padding: 12px 13px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(99, 102, 241, 0.32);
  background: linear-gradient(180deg, rgba(238, 242, 255, 0.7) 0%, rgba(255, 255, 255, 0.9) 100%);
}
.sbr-kicker {
  font-size: 11px;
  font-weight: 700;
  color: #4f4fc4;
}
.sbr-route {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 5px;
  font-size: 14px;
  font-weight: 800;
  color: var(--text-primary, #0f172a);
}
.sbr-seg {
  padding: 3px 9px;
  border-radius: 999px;
  background: #eef0ff;
  border: 1px solid rgba(91, 91, 214, 0.28);
  color: #3f3fb0;
}
.sbr-seg.to {
  background: #ecfdf5;
  border-color: rgba(13, 148, 136, 0.32);
  color: #0f766e;
}
.sbr-arrow {
  color: #98a2b3;
}
.sbr-section {
  margin-top: 10px;
}
.sbr-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--text-secondary, #475467);
  margin-bottom: 5px;
}
.sbr-claims {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.sbr-claim {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 9px;
  border-radius: 8px;
  border: 1px solid rgba(13, 148, 136, 0.2);
  background: rgba(240, 253, 250, 0.8);
  font-size: 12px;
  line-height: 1.6;
  color: #134e4a;
}
.sbr-claim-text {
  min-width: 0;
}
.sbr-claim-meta {
  margin-left: auto;
  flex: 0 0 auto;
  font-size: 10px;
  font-family: var(--font-mono, monospace);
  color: #5eaaa1;
}
.sbr-goals {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.sbr-goal {
  font-size: 11.5px;
  font-weight: 600;
  padding: 4px 9px;
  border-radius: 999px;
  border: 1px solid var(--border, #e2e8f0);
  background: var(--bg-white, #fff);
  color: var(--text-secondary, #475467);
}
.sbr-goal.is-blocked {
  border-color: rgba(220, 38, 38, 0.3);
  background: #fef2f2;
  color: #b91c1c;
}
.sbr-goal.is-done,
.sbr-goal.is-completed {
  border-color: rgba(5, 150, 105, 0.3);
  background: #ecfdf5;
  color: #047857;
}
.sbr-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 11px;
}
.sbr-btn {
  padding: 8px 16px;
  border-radius: var(--radius-md);
  border: 1.5px solid rgba(139, 92, 246, 0.5);
  background: linear-gradient(135deg, #7c3aed 0%, #8b5cf6 100%);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: filter 0.14s;
  touch-action: manipulation;
}
.sbr-btn:hover:not(:disabled) {
  filter: brightness(1.06);
}
.sbr-btn:disabled {
  opacity: 0.55;
  cursor: default;
}
.sbr-note {
  font-size: 11px;
  color: var(--text-muted, #94a3b8);
  line-height: 1.5;
}
</style>
