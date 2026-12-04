<template>
  <section class="rw-edu-view" data-edu-view="findings">
    <header class="rw-edu-view__head">
      <div>
        <p class="rw-edu-eyebrow">RESEARCH OUTPUT</p>
        <h1 class="rw-edu-view__title">科研成果</h1>
        <p class="rw-edu-view__sub">
          把分析结论整理成带证据、适用范围与教学建议的知识包，审核通过后才能发布消费。
        </p>
      </div>
    </header>

    <!-- 错误先于空态 -->
    <div v-if="store.error" class="rw-edu-state rw-edu-state--error" data-edu-error role="alert">
      <div>
        <b>科研成果加载失败</b>
        <p>{{ store.error.message }}</p>
      </div>
      <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="reload">重试</button>
    </div>

    <div v-else-if="booting" class="rw-edu-loading" role="status" aria-live="polite">
      正在读取科研成果…
    </div>

    <EducationEmpty
      v-else-if="!sortedFindings.length && !sortedPacks.length"
      title="还没有科研成果"
      description="先在数据分析中运行一次可信分析，再把结论整理为带证据与适用范围的知识包。"
    >
      <template #action>
        <button type="button" class="rw-edu-btn rw-edu-btn--ghost" @click="emit('navigate', 'analysis')">
          去做数据分析
        </button>
      </template>
    </EducationEmpty>

    <template v-else>
      <div class="rw-findings">
      <!-- 左：发现 + 知识包 -->
      <div class="rw-findings__lists">
        <section v-if="sortedFindings.length" class="rw-edu-card">
          <div class="rw-edu-card__head">
            <h3>发现</h3>
            <span class="rw-edu-card__hint">{{ sortedFindings.length }} 项</span>
          </div>
          <div class="rw-edu-card__body rw-findings__items">
            <button
              v-for="item in sortedFindings"
              :key="item.id"
              type="button"
              class="rw-findings__item"
              :class="{ 'is-active': selectedFinding && item.id === selectedFinding.id && !selectedPack }"
              data-test="finding-row"
              @click="selectFinding(item)"
            >
              <b>{{ item.title }}</b>
              <span class="rw-findings__meta">
                <span class="rw-findings__pill" :class="`is-${item.status}`">{{ statusLabel(item.status) }}</span>
                <span>{{ fmtDate(item.updated_at) }}</span>
              </span>
            </button>
          </div>
        </section>

        <section v-if="sortedPacks.length" class="rw-edu-card">
          <div class="rw-edu-card__head">
            <h3>知识包</h3>
            <span class="rw-edu-card__hint">{{ sortedPacks.length }} 个</span>
          </div>
          <div class="rw-edu-card__body rw-findings__items">
            <button
              v-for="item in sortedPacks"
              :key="item.id"
              type="button"
              class="rw-findings__item"
              :class="{ 'is-active': selectedPack && item.id === selectedPack.id }"
              data-test="pack-row"
              @click="selectPack(item)"
            >
              <b>{{ item.title }}</b>
              <span class="rw-findings__meta">
                <span class="rw-findings__pill" :class="`is-${item.status}`">{{ statusLabel(item.status) }}</span>
                <span>{{ item.knowledge_doc_id ? '已写入知识库' : '未发布' }}</span>
              </span>
            </button>
          </div>
        </section>
      </div>

      <!-- 中：详情 -->
      <div class="rw-findings__detail">
        <template v-if="selectedPack">
          <section class="rw-edu-card" data-test="pack-detail">
            <div class="rw-edu-card__head">
              <h3>{{ selectedPack.title }}</h3>
              <span class="rw-findings__pill" :class="`is-${selectedPack.status}`">
                {{ statusLabel(selectedPack.status) }}
              </span>
              <span v-if="selectedPack.knowledge_doc_id" class="rw-edu-card__hint">
                知识库文档 {{ selectedPack.knowledge_doc_id }}
              </span>
            </div>
            <div class="rw-edu-card__body rw-findings__detail-body">
              <p class="rw-findings__claim">{{ selectedPack.claim }}</p>

              <section class="rw-findings__section">
                <h4>证据</h4>
                <div v-if="selectedPack.evidence.length" class="rw-findings__chips">
                  <span v-for="(ref, idx) in selectedPack.evidence" :key="idx" class="rw-findings__chip">
                    {{ evidenceText(ref) }}
                  </span>
                </div>
                <p v-else class="rw-findings__muted">未附带证据引用。</p>
              </section>

              <section class="rw-findings__section">
                <h4>适用范围</h4>
                <p>{{ selectedPack.applicability || '未标注' }}</p>
              </section>

              <section class="rw-findings__section">
                <h4>教学建议</h4>
                <ul v-if="selectedPack.suggestions.length">
                  <li v-for="item in selectedPack.suggestions" :key="item">{{ item }}</li>
                </ul>
                <p v-else class="rw-findings__muted">未提供教学建议。</p>
              </section>

              <section class="rw-findings__section">
                <h4>已知局限</h4>
                <ul v-if="selectedPack.limitations.length">
                  <li v-for="item in selectedPack.limitations" :key="item">{{ item }}</li>
                </ul>
                <p v-else class="rw-findings__muted">未标注局限。</p>
              </section>
            </div>
          </section>
        </template>

        <template v-else-if="selectedFinding">
          <section class="rw-edu-card" data-test="finding-detail">
            <div class="rw-edu-card__head">
              <h3>{{ selectedFinding.title }}</h3>
              <span class="rw-findings__pill" :class="`is-${selectedFinding.status}`">
                {{ statusLabel(selectedFinding.status) }}
              </span>
            </div>
            <div class="rw-edu-card__body rw-findings__detail-body">
              <p class="rw-findings__claim">{{ selectedFinding.claim }}</p>

              <section class="rw-findings__section">
                <h4>证据</h4>
                <div v-if="selectedFinding.evidence.length" class="rw-findings__chips">
                  <span v-for="(ref, idx) in selectedFinding.evidence" :key="idx" class="rw-findings__chip">
                    {{ evidenceText(ref) }}
                  </span>
                </div>
                <p v-else class="rw-findings__muted">未附带证据引用。</p>
              </section>

              <section class="rw-findings__section">
                <h4>适用范围</h4>
                <p>{{ selectedFinding.applicability || '未标注' }}</p>
              </section>

              <section class="rw-findings__section">
                <h4>教学建议</h4>
                <ul v-if="selectedFinding.suggestions.length">
                  <li v-for="item in selectedFinding.suggestions" :key="item">{{ item }}</li>
                </ul>
                <p v-else class="rw-findings__muted">未提供教学建议。</p>
              </section>

              <div class="rw-findings__actions">
                <button
                  type="button"
                  class="rw-edu-btn rw-edu-btn--primary"
                  data-test="create-pack"
                  :disabled="creating || !selectedFinding"
                  @click="createPackFromFinding"
                >
                  {{ creating ? '整理中…' : '整理为知识包' }}
                </button>
              </div>
            </div>
          </section>
        </template>

        <EducationEmpty
          v-else
          title="选择一个发现或知识包"
          description="左侧列出真实发现与知识包；选择后可查看证据、适用范围与审核状态。"
        />
      </div>

      <!-- 右：审核 -->
      <aside class="rw-findings__review">
        <ReviewPanel v-if="selectedPack" :pack="selectedPack" :project-id="projectId" />
        <section v-else class="rw-edu-card rw-findings__review-empty">
          <div class="rw-edu-card__body">
            <h3>成果流程</h3>
            <ol class="rw-findings__steps">
              <li>从分析结果提炼可检验发现</li>
              <li>整理为知识包（结论 / 证据 / 适用范围）</li>
              <li>审核真实性 · 数学正确性 · 教学适用性</li>
              <li>发布到知识库，供学生 / 教师端消费</li>
            </ol>
            <p class="rw-findings__muted">选择或创建一个知识包后，在这里提交审核与发布。</p>
          </div>
        </section>
      </aside>
      </div>

      <!-- 消费预览属于同一内容分支：错误 / loading / 空态时绝不与选中知识包同时出现。 -->
      <ConsumptionPreview v-if="selectedPack" :pack="selectedPack" class="rw-findings__preview" />
    </template>
  </section>
</template>

<script setup lang="ts">
/**
 * 教育科研 · 科研成果（Task 10）。
 *
 * 数据链：`store.findings` → `createPack` → `store.packs` → `ReviewPanel`
 * （reviewPack / publishPack）→ `ConsumptionPreview`。纪律：
 *  - 只有真实 finding 字段进入创建请求，不额外伪造样本量；
 *  - 审核发布门由 ReviewPanel 与后端共同保证，UI 只在 `approved + 三项全 true` 时允许 publish；
 *  - 错误先于空态；无发现 / 无知识包时显示诚实空态并引导去做分析。
 */
import { computed, onMounted, ref, watch } from 'vue'
import EducationEmpty from './components/EducationEmpty.vue'
import ReviewPanel from './components/ReviewPanel.vue'
import ConsumptionPreview from './components/ConsumptionPreview.vue'
import { useEducationStore } from '../stores/education'
import type { CreatePackInput, EduEvidenceRef, EduFinding, EduPack } from '../api/types'
import type { EducationSection } from './EducationSidebar.vue'

const props = withDefaults(
  defineProps<{
    projectId: string
    /** 工作区壳层统一加载时传 false，避免重复请求。 */
    autoLoad?: boolean
    /** 壳层正在按当前环节重拉（项目切换 / 侧栏进入）：盖住空列表闪烁。 */
    reloading?: boolean
  }>(),
  { autoLoad: true, reloading: false },
)

const emit = defineEmits<{ (e: 'navigate', section: EducationSection): void }>()

const store = useEducationStore()

const booting = ref(false)
const creating = ref(false)
const selectedFindingId = ref<string | null>(null)
const selectedPackId = ref<string | null>(null)

const sortedFindings = computed(() =>
  [...store.findings].sort((a, b) =>
    String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  ),
)
const sortedPacks = computed(() =>
  [...store.packs].sort((a, b) =>
    String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  ),
)

const selectedFinding = computed<EduFinding | null>(
  () =>
    sortedFindings.value.find((item) => item.id === selectedFindingId.value) ??
    sortedFindings.value[0] ??
    null,
)
const selectedPack = computed<EduPack | null>(
  () => sortedPacks.value.find((item) => item.id === selectedPackId.value) ?? null,
)

watch(
  () => sortedFindings.value.map((item) => item.id).join('|'),
  () => {
    if (!sortedFindings.value.some((item) => item.id === selectedFindingId.value)) {
      selectedFindingId.value = sortedFindings.value[0]?.id ?? null
    }
  },
  { immediate: true },
)

watch(
  () => sortedPacks.value.map((item) => item.id).join('|'),
  () => {
    if (!sortedPacks.value.some((item) => item.id === selectedPackId.value)) {
      selectedPackId.value = null
    }
  },
)

/** 壳层重拉期间同步进入 loading，避免 beginProject 清空数组后闪「还没有科研成果」。 */
watch(
  () => props.reloading,
  (value) => {
    booting.value = value
  },
  { immediate: true },
)

const STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  review: '审核中',
  approved: '已通过',
  published: '已发布',
  rejected: '已退回',
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] || status
}

function fmtDate(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function evidenceText(ref: EduEvidenceRef): string {
  const parts: string[] = []
  if (ref.analysis_id) parts.push(`分析 ${ref.analysis_id}`)
  if (ref.metric) parts.push(String(ref.metric))
  if (ref.value != null) parts.push(String(ref.value))
  return parts.join(' · ') || '证据引用'
}

function selectFinding(item: EduFinding): void {
  selectedFindingId.value = item.id
  selectedPackId.value = null
}

function selectPack(item: EduPack): void {
  selectedPackId.value = item.id
  selectedFindingId.value = item.finding_id
}

async function createPackFromFinding(): Promise<void> {
  const finding = selectedFinding.value
  if (!finding || creating.value) return

  const input: CreatePackInput = {
    finding_id: finding.id,
    title: finding.title,
    claim: finding.claim,
    evidence: finding.evidence,
    applicability: finding.applicability,
    suggestions: finding.suggestions,
    limitations: finding.limitations,
  }

  creating.value = true
  const created = await store.createPack(props.projectId, input)
  creating.value = false
  if (created) {
    selectedPackId.value = created.id
    selectedFindingId.value = created.finding_id
  }
}

/**
 * 进入视图 / 重试 / 切项目时的加载顺序：**先恢复 datasets，再加载 findings / packs**。
 * 否则数据集加载失败后，仅重拉 findings/packs 会用成功响应清掉 `store.error`，
 * 而 `loaded` 仍是 false，Overview / Dataset / Analysis 会永久停在 loading（I7）。
 */
async function boot(pid: string): Promise<void> {
  booting.value = true
  try {
    if (!store.loaded || store.activeProjectId !== pid) await store.loadDatasets(pid)
    if (!store.loaded) return
    await Promise.all([store.loadFindings(pid), store.loadPacks(pid)])
  } finally {
    booting.value = false
  }
}

function reload(): void {
  if (!props.projectId) return
  void boot(props.projectId)
}

onMounted(() => {
  if (!props.autoLoad || !props.projectId) return
  void boot(props.projectId)
})

watch(
  () => props.projectId,
  (pid) => {
    if (!props.autoLoad || !pid) return
    void boot(pid)
  },
)
</script>

<style scoped>
.rw-edu-view {
  max-width: 1280px;
  margin: 0 auto;
  padding: 22px 24px 44px;
}
.rw-edu-view__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 16px;
}
.rw-edu-view__title {
  margin: 0;
  font-size: 23px;
  line-height: 1.2;
  letter-spacing: -0.02em;
  color: var(--rw-text);
}
.rw-edu-view__sub {
  margin: 5px 0 0;
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
  color: var(--rw-text-2);
}
.rw-edu-eyebrow {
  margin: 0 0 3px;
  color: var(--rw-primary);
  font-size: 10px;
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.16em;
  text-transform: uppercase;
}
.rw-edu-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 34px;
  padding: 0 14px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-bold);
  white-space: nowrap;
  cursor: pointer;
}
.rw-edu-btn:hover {
  border-color: var(--rw-border-strong);
  color: var(--rw-text);
}
.rw-edu-btn--primary {
  border-color: transparent;
  background: var(--rw-edu-gradient-brand);
  color: var(--rw-surface);
}
.rw-edu-btn--ghost {
  background: transparent;
}
.rw-edu-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.rw-edu-state {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 18px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
}
.rw-edu-state--error {
  border-color: var(--rw-danger);
  background: var(--rw-danger-soft);
}
.rw-edu-state--error b {
  font-size: var(--rw-fs-h3);
  color: var(--rw-danger);
}
.rw-edu-state--error p {
  margin: 4px 0 0;
  font-size: var(--rw-fs-sm);
  color: var(--rw-text-2);
}
.rw-edu-loading {
  padding: 34px 20px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  color: var(--rw-text-3);
  font-size: var(--rw-fs-sm);
  text-align: center;
}
.rw-edu-card {
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius-lg);
  background: var(--rw-surface);
  box-shadow: var(--rw-shadow-card);
}
.rw-edu-card__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 14px 16px 0;
}
.rw-edu-card__head h3 {
  margin: 0;
  font-size: var(--rw-fs-h3);
  color: var(--rw-text);
}
.rw-edu-card__hint {
  font-size: var(--rw-fs-xs);
  color: var(--rw-text-3);
}
.rw-edu-card__body {
  padding: 12px 16px 16px;
}

.rw-findings {
  display: grid;
  grid-template-columns: 284px minmax(0, 1fr) 268px;
  gap: 12px;
  align-items: start;
}
.rw-findings__lists {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.rw-findings__items {
  display: flex;
  flex-direction: column;
  padding-top: 8px;
}
.rw-findings__item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  padding: 10px 2px;
  border: none;
  border-top: var(--rw-border-w) solid var(--rw-border);
  background: transparent;
  font-family: var(--rw-font-sans);
  text-align: left;
  cursor: pointer;
}
.rw-findings__item:first-child {
  border-top: 0;
}
.rw-findings__item:hover {
  background: var(--rw-surface-2);
}
.rw-findings__item.is-active {
  background: var(--rw-primary-softer);
  box-shadow: inset 3px 0 0 var(--rw-primary);
  padding-left: 8px;
}
.rw-findings__item b {
  color: var(--rw-text);
  font-size: var(--rw-fs-sm);
  line-height: 1.42;
}
.rw-findings__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
}
.rw-findings__pill {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 7px;
  border-radius: var(--rw-radius-pill);
  background: var(--rw-inset);
  color: var(--rw-text-2);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
  white-space: nowrap;
}
.rw-findings__pill.is-approved,
.rw-findings__pill.is-published {
  background: var(--rw-success-soft);
  color: var(--rw-success);
}
.rw-findings__pill.is-review {
  background: var(--rw-warning-soft);
  color: var(--rw-warning);
}
.rw-findings__pill.is-rejected {
  background: var(--rw-danger-soft);
  color: var(--rw-danger);
}

.rw-findings__detail {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.rw-findings__detail-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.rw-findings__claim {
  margin: 0 0 10px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-body);
  line-height: var(--rw-lh-body);
}
.rw-findings__section {
  margin-top: 12px;
  padding-top: 12px;
  border-top: var(--rw-border-w) solid var(--rw-border);
}
.rw-findings__section h4 {
  margin: 0 0 6px;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  font-weight: var(--rw-fw-bold);
  letter-spacing: 0.05em;
  text-transform: uppercase;
}
.rw-findings__section p {
  margin: 0;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
}
.rw-findings__section ul {
  margin: 0;
  padding-left: 16px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
}
.rw-findings__section li {
  margin: 3px 0;
}
.rw-findings__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.rw-findings__chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 8px;
  border-radius: var(--rw-radius-sm);
  background: var(--rw-primary-soft);
  color: var(--rw-primary);
  font-size: var(--rw-fs-xs);
}
.rw-findings__muted {
  margin: 0;
  color: var(--rw-text-3);
  font-size: var(--rw-fs-xs);
  line-height: var(--rw-lh-body);
}
.rw-findings__actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.rw-findings__review {
  min-width: 0;
}
.rw-findings__review-empty h3 {
  margin: 0 0 8px;
  color: var(--rw-text);
  font-size: var(--rw-fs-h3);
}
.rw-findings__steps {
  margin: 0 0 10px;
  padding-left: 17px;
  color: var(--rw-text-2);
  font-size: var(--rw-fs-sm);
  line-height: var(--rw-lh-body);
}
.rw-findings__steps li {
  margin: 4px 0;
}
@media (max-width: 1600px) {
  .rw-findings {
    grid-template-columns: 258px minmax(0, 1fr);
  }
  .rw-findings__review {
    grid-column: 2;
  }
}
@media (max-width: 1100px) {
  .rw-findings {
    grid-template-columns: 1fr;
  }
  .rw-findings__review {
    grid-column: 1;
  }
}
.rw-findings__preview {
  margin-top: 12px;
}
</style>
