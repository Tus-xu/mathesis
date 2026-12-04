<template>
  <section class="rw-consumption" data-test="consumption-preview" aria-label="消费预览">
    <header class="rw-consumption__head">
      <h3>消费预览</h3>
      <span class="rw-consumption__status" :class="{ 'is-published': isPublished }">
        {{ isPublished ? '已进入知识库' : '发布后可被消费' }}
      </span>
    </header>

    <div class="rw-consumption__grid">
      <!-- 学生知识卡：只用 pack 的 title / claim / suggestions / applicability -->
      <article class="rw-consumption__card" data-test="student-card">
        <span class="rw-consumption__kicker">STUDENT · 学生知识卡</span>
        <h4>{{ pack.title }}</h4>
        <p>{{ pack.claim }}</p>
        <ul v-if="pack.suggestions.length">
          <li v-for="item in pack.suggestions" :key="item">{{ item }}</li>
        </ul>
        <small>适用：{{ pack.applicability || '未标注' }}</small>
      </article>

      <!-- 教师备课参考：沿用同一份 pack 字段，不额外推断教学指标 -->
      <article class="rw-consumption__card" data-test="teacher-card">
        <span class="rw-consumption__kicker">TEACHER · 教师备课参考</span>
        <h4>{{ pack.title }}</h4>
        <p>{{ pack.claim }}</p>
        <dl>
          <div>
            <dt>适用范围</dt>
            <dd>{{ pack.applicability || '未标注' }}</dd>
          </div>
          <div>
            <dt>教学建议</dt>
            <dd>
              <template v-if="pack.suggestions.length">
                {{ pack.suggestions.join('；') }}
              </template>
              <template v-else>未提供</template>
            </dd>
          </div>
          <div>
            <dt>已知局限</dt>
            <dd>
              <template v-if="pack.limitations.length">
                {{ pack.limitations.join('；') }}
              </template>
              <template v-else>未提供</template>
            </dd>
          </div>
        </dl>
        <small>
          {{ evidenceCount }} 条证据<template v-if="pack.knowledge_doc_id">
            · 知识库文档 {{ pack.knowledge_doc_id }}</template>
        </small>
      </article>
    </div>

    <p class="rw-consumption__note">
      预览内容逐字来自知识包的结论、证据、适用范围与局限；不添加未经验证的消费数据。
    </p>
  </section>
</template>

<script setup lang="ts">
/**
 * 知识包消费预览（教育科研 · Task 10）。
 *
 * 学生知识卡 / 教师备课参考由同一份 EduPack 字段派生：标题、结论、建议、
 * 适用范围、局限、证据条数、knowledge_doc_id。不出现任何占位阅读量 / 使用次数。
 */
import { computed } from 'vue'
import type { EduPack } from '../../api/types'

const props = defineProps<{ pack: EduPack }>()

const isPublished = computed(() => props.pack.status === 'published')
const evidenceCount = computed(() => (Array.isArray(props.pack.evidence) ? props.pack.evidence.length : 0))
</script>

<style scoped>
.rw-consumption {
  padding: 14px 15px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-consumption__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 11px;
}
.rw-consumption__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-consumption__status {
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-consumption__status.is-published {
  color: var(--rw-success);
  font-weight: var(--rw-fw-bold);
}
.rw-consumption__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 11px;
}
.rw-consumption__card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 12px 13px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-md);
  background: var(--rw-surface-2);
}
.rw-consumption__kicker {
  color: var(--rw-primary);
  font-size: 9.5px;
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.1em;
}
.rw-consumption__card h4 {
  margin: 0;
  color: var(--rw-text);
  font-size: var(--rw-fs-body);
  line-height: 1.4;
}
.rw-consumption__card p {
  margin: 0;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
}
.rw-consumption__card ul {
  margin: 0;
  padding-left: 15px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
}
.rw-consumption__card li {
  margin: 2px 0;
}
.rw-consumption__card small {
  margin-top: auto;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-consumption__card dl {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0;
}
.rw-consumption__card dl div {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr);
  gap: 6px;
}
.rw-consumption__card dt {
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-consumption__card dd {
  margin: 0;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-consumption__note {
  margin: 10px 0 0;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
@media (max-width: 900px) {
  .rw-consumption__grid {
    grid-template-columns: 1fr;
  }
}
</style>
