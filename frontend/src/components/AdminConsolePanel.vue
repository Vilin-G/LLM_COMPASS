<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  FolderOpenOutlined,
  LineChartOutlined,
  SafetyOutlined,
} from '@ant-design/icons-vue'
import { useConversationsStore } from '@/stores/conversations'
import AdminKnowledgePanel from './admin/AdminKnowledgePanel.vue'
import AdminMetricsPanel from './admin/AdminMetricsPanel.vue'
import AdminSecurityPanel from './admin/AdminSecurityPanel.vue'

type AdminTab = 'knowledge' | 'metrics' | 'security'

const store = useConversationsStore()
const isAdmin = computed(
  () => store.role === 'admin' || (!store.authEnforced && !store.authRequired),
)
const activeTab = ref<AdminTab>('knowledge')

const tabs: Array<{ key: AdminTab; label: string; hint: string }> = [
  { key: 'knowledge', label: '知识库与索引', hint: '笔记写入与增量同步' },
  { key: 'metrics', label: '指标与运行', hint: '内存指标与并发限流' },
  { key: 'security', label: '用户与安全', hint: '会话、反馈与审计' },
]
</script>

<template>
  <main class="workspace-page admin-page">
    <div class="workspace-inner admin-inner">
      <header class="page-head admin-page-head">
        <div class="page-head-copy">
          <p class="page-eyebrow">GOVERNANCE · 运行与治理</p>
          <h2 class="page-title">运行与治理</h2>
          <p class="page-subtitle">知识库索引、服务运行与访问安全的集中观测台</p>
        </div>
        <div class="page-head-side">
          <span class="stat-pill admin-identity-pill">
            <SafetyOutlined />
            <span>
              {{ store.role === 'guest' ? '访客' : store.authenticated ? '管理员' : '本机模式' }}
            </span>
          </span>
        </div>
      </header>

      <div v-if="!isAdmin" class="paper-state is-error" role="alert">
        <p class="paper-state-title">运行与治理仅管理员可见</p>
        <p class="paper-state-desc">当前身份没有访问管理控制台的权限。</p>
      </div>

      <template v-else>
        <div class="admin-tabs" role="tablist" aria-label="运行与治理分区">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            role="tab"
            class="admin-tab"
            :class="{ 'is-active': activeTab === tab.key }"
            :aria-selected="activeTab === tab.key"
            :data-tab="tab.key"
            @click="activeTab = tab.key"
          >
            <FolderOpenOutlined
              v-if="tab.key === 'knowledge'"
              class="admin-tab-icon"
            />
            <LineChartOutlined
              v-else-if="tab.key === 'metrics'"
              class="admin-tab-icon"
            />
            <SafetyOutlined v-else class="admin-tab-icon" />
            <span class="admin-tab-copy">
              <strong>{{ tab.label }}</strong>
              <small>{{ tab.hint }}</small>
            </span>
          </button>
        </div>

        <div class="admin-tab-body" role="tabpanel">
          <AdminKnowledgePanel v-if="activeTab === 'knowledge'" />
          <AdminMetricsPanel v-else-if="activeTab === 'metrics'" />
          <AdminSecurityPanel v-else />
        </div>
      </template>
    </div>
  </main>
</template>
