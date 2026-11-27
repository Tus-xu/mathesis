<template>
  <!-- 引导式解题 v4 §4.2 / §8.1：插问结束后的恢复卡（socratic_resume）。
       “我们回到刚才的目标：<目标提示>” + 一次性“回到这道题”按钮；
       不自动拉回、不夺焦点，学生主动点击才恢复原状态/原目标/原卡。 -->
  <div class="soc-resume" data-soc-resume="">
    <div class="srs-kicker">↩ 回到刚才的目标</div>
    <div class="srs-goal" data-resume-goal="">{{ goalLabel }}</div>
    <div v-if="goalHint" class="srs-hint" data-resume-hint="">{{ goalHint }}</div>
    <div class="srs-actions">
      <button
        type="button"
        class="srs-btn"
        data-resume-action="resume"
        :disabled="sent"
        @click="onResume"
      >{{ sent ? '已回到这道题' : '回到这道题' }}</button>
      <span class="srs-note">不会自动推进，你说了算。</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  /** 原目标短标签，如“椭圆的离心率” */
  goal_label: { type: String, default: '' },
  /** 原目标提示（不泄题，只指回当前这一步） */
  goal_hint: { type: String, default: '' },
  /** 一次性恢复票（{id, generation} 或纯 id，原样透传） */
  resume_ticket: { type: [Object, String], default: null },
})

const emit = defineEmits(['resume'])

const goalLabel = computed(() => String(props.goal_label || '').trim() || '刚才那一步')
const goalHint = computed(() => String(props.goal_hint || '').trim())
const sent = ref(false)

function ticketId() {
  const t = props.resume_ticket
  if (!t) return ''
  if (typeof t === 'string') return t
  return String(t.id || t.ticket || '')
}

function onResume() {
  if (sent.value) return
  sent.value = true
  emit('resume', {
    ticket: ticketId(),
    resume_ticket: props.resume_ticket || null,
  })
}
</script>

<style scoped>
.soc-resume {
  margin-top: 10px;
  padding: 12px 13px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(13, 148, 136, 0.32);
  background: rgba(240, 253, 250, 0.68);
}
.srs-kicker {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: #0f766e;
}
.srs-goal {
  margin-top: 3px;
  font-size: 14px;
  font-weight: 800;
  color: var(--text-primary, #0f172a);
  line-height: 1.4;
}
.srs-hint {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-secondary, #475467);
}
.srs-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 9px;
}
.srs-btn {
  padding: 8px 16px;
  border-radius: var(--radius-md);
  border: 1.5px solid rgba(13, 148, 136, 0.55);
  background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: filter 0.14s;
  touch-action: manipulation;
}
.srs-btn:hover:not(:disabled) {
  filter: brightness(1.06);
}
.srs-btn:disabled {
  opacity: 0.55;
  cursor: default;
}
.srs-note {
  font-size: 11px;
  color: var(--text-muted, #94a3b8);
}
</style>
