<template>
  <div class="rw-edu-shell" data-research-app>
    <GlobalHeader
      mode="education"
      :project="project.current"
      :projects="project.list"
      :project-id="projectId"
      :user-name="userName"
      :user-avatar="userAvatar"
      @select-project="onSelectProject"
      @change-workspace="onWorkspaceChange"
    />

    <div class="rw-edu-shell__body">
      <EducationSidebar
        :active="active"
        :project-name="project.current ? project.current.name : ''"
        :datasets="education.datasets"
        @navigate="onNavigate"
      />

      <main class="rw-edu-shell__main">
        <EducationOverview
          v-if="active === 'overview'"
          :project-id="projectId"
          :auto-load="false"
          @navigate="onNavigate"
        />
        <DatasetView
          v-else-if="active === 'datasets'"
          :project-id="projectId"
          :auto-load="false"
          @navigate="onNavigate"
          @select-dataset="onSelectDataset"
        />
        <div v-else class="rw-edu-shell__placeholder">
          <EducationEmpty
            v-if="active === 'analysis'"
            title="数据分析尚未开放"
            description="分析能力正在接入。当前可先在「研究数据集」查看聚合快照、变量字典与数据时间窗。"
          >
            <template #action>
              <button type="button" class="rw-edu-shell__btn" @click="onNavigate('datasets')">
                查看研究数据集
              </button>
            </template>
          </EducationEmpty>
          <EducationEmpty
            v-else
            title="科研成果尚未开放"
            description="成果沉淀能力正在接入。分析完成后，结论会在这里整理为带证据与适用范围的待审阅知识包。"
          >
            <template #action>
              <button type="button" class="rw-edu-shell__btn" @click="onNavigate('datasets')">
                查看研究数据集
              </button>
            </template>
          </EducationEmpty>
        </div>
      </main>

      <!-- 与 READ/WRITE 共用同一个 ResearchAgentPanel 组件；本视图只持有一个实例。 -->
      <section class="rw-edu-shell__agent" aria-label="Research Agent">
        <ResearchAgentPanel :project-id="projectId" />
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
/**
 * 教育科研工作区（Task 9 · `/research-workspace/:projectId/education`）。
 *
 * 结构（原型 `education-research-v1.html` 的布局 / 密度基线）：
 *   GlobalHeader（复用，mode=education，显示项目选择器）
 *   → 左 300px 教育科研导航 → 中栏自适应（概览 / 数据集）→ 右 340px Research Agent。
 *
 * 纪律：
 *  - 项目列表 / 当前项目来自 `useRwProjectStore`，数据集来自 `useEducationStore`；
 *  - Agent 上下文**只含聚合摘要与样本量**（`datasetId / sampleSize / summary`），
 *    不含学生标识、学号或作答原文；
 *  - 切换 READ / WRITE 只改路由与 context.mode，不改变本页内部布局，也不重建设计。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import GlobalHeader from '../shell/GlobalHeader.vue'
import ResearchAgentPanel from '../agent/ResearchAgentPanel.vue'
import EducationSidebar, { type EducationSection } from './EducationSidebar.vue'
import EducationOverview from './EducationOverview.vue'
import DatasetView from './DatasetView.vue'
import EducationEmpty from './components/EducationEmpty.vue'
import { useRwProjectStore } from '../stores/project'
import { useEducationStore } from '../stores/education'
import { useRwAgentStore } from '../stores/agent'
import { useAuthStore } from '@/stores/auth'
import type { EduDataset, ResearchMode } from '../api/types'
import '../tokens/research-tokens.css'

const route = useRoute()
const router = useRouter()
const project = useRwProjectStore()
const education = useEducationStore()
const agent = useRwAgentStore()
const auth = useAuthStore()

const active = ref<EducationSection>('overview')
const selectedDatasetId = ref('')

const projectId = computed(() => {
  const raw = route.params.projectId
  return typeof raw === 'string' && raw ? raw : ''
})

const userName = computed(() => {
  const u = auth.user as { nickname?: string; name?: string } | null
  const nm = u?.nickname || u?.name || ''
  if (nm) return nm
  return u ? '研究者' : '未登录'
})

const userAvatar = computed(() => {
  const u = auth.user as { avatar_url?: string | null } | null
  return u?.avatar_url || ''
})

/* ───────────── 项目 / 数据集加载 ───────────── */

function rememberLocation(pid: string, mode: ResearchMode): void {
  try {
    if (pid) localStorage.setItem('ma_research_last_project', pid)
    localStorage.setItem('ma_research_last_workspace', mode)
  } catch {
    /* 隐私模式忽略 */
  }
}

async function loadProject(pid: string): Promise<void> {
  if (!pid) return
  agent.setContext({ mode: 'education' })
  rememberLocation(pid, 'education')
  await Promise.all([
    project.loadList(),
    project.open(pid),
    education.loadDatasets(pid),
  ])
}

onMounted(() => {
  if (projectId.value) void loadProject(projectId.value)
})

watch(projectId, (pid) => {
  if (pid) void loadProject(pid)
})

/* ───────────── Agent 上下文（只含聚合摘要） ───────────── */

const latestDataset = computed<EduDataset | null>(() => {
  if (!education.datasets.length) return null
  return [...education.datasets].sort((a, b) =>
    String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
  )[0]
})

const contextDataset = computed<EduDataset | null>(() => {
  return (
    education.datasets.find((ds) => ds.id === selectedDatasetId.value) ||
    latestDataset.value
  )
})

function educationSummary(ds: EduDataset | null): string {
  const projectName = project.current?.name || '当前项目'
  if (!ds) {
    return `教育科研 · ${projectName} · 暂无可用匿名聚合快照（仅聚合摘要，不含学生标识或原文）`
  }
  return [
    `教育科研 · ${projectName}`,
    `数据集 ${education.datasets.length} 个`,
    `当前快照《${ds.name}》(${ds.version})`,
    `样本 ${ds.sample_size}`,
    `作答 ${ds.record_count}`,
    `知识点 ${ds.kps_count}`,
    '仅聚合摘要，不含学生标识或原文',
  ].join(' · ')
}

const contextSignature = computed(() => {
  const ds = contextDataset.value
  return [
    education.datasets.length,
    ds?.id ?? '',
    ds?.updated_at ?? '',
    project.current?.name ?? '',
  ].join('|')
})

watch(
  contextSignature,
  () => {
    const ds = contextDataset.value
    agent.setContext({
      mode: 'education',
      education: {
        datasetId: ds?.id ?? '',
        sampleSize: ds?.sample_size ?? 0,
        summary: educationSummary(ds),
      },
    })
  },
  { immediate: true },
)

/* ───────────── 交互 ───────────── */

function onNavigate(section: EducationSection): void {
  active.value = section
}

function onSelectDataset(ds: EduDataset): void {
  selectedDatasetId.value = ds.id
}

function onSelectProject(id: string): void {
  if (!id || id === projectId.value) return
  rememberLocation(id, 'education')
  void router.push(`/research-workspace/${id}/education`)
}

function onWorkspaceChange(mode: ResearchMode): void {
  if (mode === 'education') return
  const pid = projectId.value
  if (!pid) {
    void router.push('/research-workspace/workspace')
    return
  }
  agent.setContext({ mode })
  rememberLocation(pid, mode)
  void router.push(`/research-workspace/${pid}/${mode}`)
}
</script>

<style scoped>
.rw-edu-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100vh;
  min-height: 0;
  overflow: hidden;
  background: var(--rw-app-bg);
  color: var(--rw-text);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-body);
  line-height: var(--rw-lh-body);
}
.rw-edu-shell *,
.rw-edu-shell *::before,
.rw-edu-shell *::after {
  box-sizing: border-box;
}
.rw-edu-shell__body {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr) 340px;
  overflow: hidden;
}
.rw-edu-shell__main {
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
}
.rw-edu-shell__agent {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-left: var(--rw-border-w) solid var(--rw-border);
  background: var(--rw-surface);
}
.rw-edu-shell__agent > :deep(*) {
  flex: 1 1 auto;
  min-height: 0;
}
.rw-edu-shell__placeholder {
  max-width: 1180px;
  margin: 0 auto;
  padding: 22px 24px 44px;
}
.rw-edu-shell__btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  padding: 0 12px;
  border: var(--rw-border-w) solid var(--rw-border);
  border-radius: var(--rw-radius);
  background: var(--rw-surface);
  color: var(--rw-text-2);
  font-family: var(--rw-font-sans);
  font-size: var(--rw-fs-sm);
  font-weight: var(--rw-fw-semibold);
  cursor: pointer;
}
.rw-edu-shell__btn:hover {
  border-color: var(--rw-primary);
  color: var(--rw-primary);
}
</style>
