<template>
  <section class="page" data-module="recovery_handover">
    <header class="page-head">
      <div>
        <h2>回收交接</h2>
        <p class="page-desc">
          设备回收生成回收处置单：收机人先接手，判断校准是否已结清，再决定继续完成校准还是直接归档。
          归档后本轮校准事实留在处置单上。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" data-testid="back-to-equipment" to="/equipment_deploy">
          返回设备部署
        </RouterLink>
        <button class="btn" data-testid="refresh-recovery" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>设备编号</span>
        <input v-model="equipment" data-testid="filter-equipment" placeholder="按设备编号检索" />
      </label>
      <label class="filter-item">
        <span>处置单状态</span>
        <select v-model="status" data-testid="filter-status">
          <option value="">全部</option>
          <option v-for="item in STATUSES" :key="item" :value="item">{{ item }}</option>
        </select>
      </label>
      <button class="btn" data-testid="query-recovery" type="submit">查询</button>
      <button class="btn ghost" type="button" @click="reset">重置条件</button>
    </form>

    <div class="recovery-list">
      <article
        v-for="row in rows"
        :key="String(row.id)"
        class="recovery-card"
        :data-testid="`handover-${row['处置单号']}`"
        :data-status="String(row.status)"
      >
        <header class="recovery-head">
          <div>
            <strong>{{ row['处置单号'] }}</strong>
            <span class="recovery-status" :class="statusClass(String(row.status))">{{ row.status }}</span>
            <span v-if="row['回执暂扣']" class="recovery-badge">回执暂扣</span>
            <span v-else-if="row['校准已移交']" class="recovery-badge ok">校准已移交</span>
          </div>
          <div class="page-actions">
            <button
              v-for="action in row['可执行动作'] || []"
              :key="action"
              class="btn"
              type="button"
              :data-testid="`handover-action-${row['处置单号']}-${action}`"
              @click="openAction(row, action)"
            >
              {{ action }}
            </button>
          </div>
        </header>

        <dl class="recovery-facts">
          <div><dt>设备</dt><dd>{{ row['设备编号'] }} · {{ row['设备类型'] }}</dd></div>
          <div><dt>部署站点</dt><dd>{{ row['部署站点'] }}（原部署记录 {{ row['原部署记录'] }}）</dd></div>
          <div><dt>交接 / 接手</dt><dd>{{ row['交接人'] || '—' }} → {{ row['接手人'] || '待接手' }}</dd></div>
          <div><dt>本轮校准</dt><dd>{{ row['校准项目'] || '—' }} · {{ row['校准交接状态'] || '—' }}</dd></div>
          <div><dt>回执</dt><dd>{{ row['回执编号'] }}<span v-if="row['回执暂扣']">（暂扣：{{ row['暂扣原因'] }}）</span></dd></div>
          <div><dt>下一步</dt><dd>{{ row['下一步建议'] }}</dd></div>
        </dl>

        <p
          class="recovery-verdict"
          :class="verdictClass(row)"
          :data-testid="`handover-verdict-${row['处置单号']}`"
        >
          {{ verdictText(row) }}
          <span v-if="row['归档判断'] && row['归档判断']['校准当前状态']">
            （校准当前为「{{ row['归档判断']['校准当前状态'] }}」）
          </span>
        </p>

        <div v-if="row['status'] === '已归档' && row['归档后保留校准事实']" class="recovery-archive">
          <h4>本轮校准事实</h4>
          <dl class="recovery-facts">
            <div><dt>校准编号</dt><dd>{{ row['归档后保留校准事实']['校准编号'] }}</dd></div>
            <div><dt>校准项目</dt><dd>{{ row['归档后保留校准事实']['校准项目'] }}</dd></div>
            <div><dt>确认时状态</dt><dd>{{ row['归档后保留校准事实']['确认时状态'] }}</dd></div>
            <div><dt>实测值 / 偏差</dt><dd>{{ row['归档后保留校准事实']['实测值'] }} / {{ row['归档后保留校准事实']['偏差'] }}</dd></div>
            <div><dt>校准人 / 日期</dt><dd>{{ row['归档后保留校准事实']['校准人'] }} · {{ row['归档后保留校准事实']['校准日期'] }}</dd></div>
          </dl>
        </div>
      </article>

      <p v-if="!rows.length" class="empty-state">
        暂无回收处置单：在设备部署页对需要回收的设备执行「回收设备」即可生成。
      </p>
    </div>

    <div v-if="pendingAction" class="modal-backdrop" data-testid="handover-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction.action }} · {{ pendingAction.row['处置单号'] }}</h3>
        <p class="page-desc">{{ actionHint }}</p>
        <label v-for="field in actionFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input
            v-model="actionValues[field]"
            :data-testid="`handover-field-${field}`"
            :placeholder="placeholders[field] || ''"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-handover-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认执行' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 张回收处置单</span>
      <span v-if="message" :class="messageOk ? 'ok-text' : 'error-text'" data-testid="handover-message">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { listHandovers, runHandoverAction } from '@/api/backend-service'
import type { HandoverRow } from '@/data/types'

const STATUSES = ['待接手', '处理中', '待校准结清', '已归档']
const route = useRoute()
const rows = ref<HandoverRow[]>([])
const total = ref(0)
const equipment = ref('')
const status = ref('')
const message = ref('')
const messageOk = ref(false)
const pendingAction = ref<{ action: string; row: HandoverRow } | null>(null)
const actionValues = ref<Record<string, string>>({})
const acting = ref(false)

const placeholders: Record<string, string> = {
  接手人: '填写实际收机人',
  说明: '例如：校准结果不合格，需继续校准',
  结论: '例如：迟到校准已确认，同意归档',
  回执编号: '填写处置单上的原回执编号',
}

const stats = computed(() => [
  { label: '处置单总数', value: total.value },
  {
    label: '待处理',
    value: rows.value.filter((row) => ['待接手', '处理中', '待校准结清'].includes(String(row.status))).length,
  },
  { label: '已归档', value: rows.value.filter((row) => row.status === '已归档').length },
])

const actionFields = computed(() => {
  const action = pendingAction.value?.action
  if (action === '接手处置单') return ['接手人']
  if (action === '退回继续校准') return ['说明']
  if (action === '确认处置归档') return ['结论']
  if (action === '按回执编号重发') return ['回执编号']
  return []
})

const actionHint = computed(() => {
  const action = pendingAction.value?.action
  const row = pendingAction.value?.row
  if (action === '接手处置单') {
    return `接手后才会开放归档：当前校准为「${row?.['归档判断']?.['校准当前状态'] || '未知'}」。`
  }
  if (action === '确认处置归档') {
    return '只有校准已确认结果且没有暂扣回执时才可归档；归档后本轮校准事实保留在处置单上。'
  }
  if (action === '按回执编号重发') {
    return `交接与校准结果同时提交时回执被暂扣一次，请按原编号 ${row?.['回执编号'] || ''} 重发。`
  }
  return ''
})

function verdictText(row: HandoverRow): string {
  if (row.status === '已归档') return '归档判断：已归档，本轮校准事实随单保留'
  if (row['归档判断'] && row['归档判断']['可直接归档']) return '归档判断：可直接归档'
  return '归档判断：仍须确认（先继续完成校准）'
}

function verdictClass(row: HandoverRow): string {
  return row['归档判断'] && row['归档判断']['可直接归档'] ? 'ok' : 'warn'
}

function statusClass(value: string): string {
  if (value === '已归档') return 'ok'
  if (value === '待接手') return 'warn'
  return 'info'
}

function reset() {
  equipment.value = ''
  status.value = ''
  void reload()
}

function openAction(row: HandoverRow, action: string) {
  pendingAction.value = { action, row }
  actionValues.value = Object.fromEntries(actionFields.value.map((field) => [field, '']))
  if (action === '按回执编号重发') {
    actionValues.value['回执编号'] = String(row['回执编号'] || '')
  }
}

async function submitAction() {
  if (!pendingAction.value) return
  const { action, row } = pendingAction.value
  acting.value = true
  try {
    const result = await runHandoverAction(Number(row.id), action, actionValues.value)
    message.value = result.message
    messageOk.value = result.ok
    if (result.ok) pendingAction.value = null
    await reload()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '操作失败'
    messageOk.value = false
  } finally {
    acting.value = false
  }
}

async function reload() {
  const filters: Record<string, string> = {}
  if (equipment.value) filters.equipment = equipment.value
  if (status.value) filters.status = status.value
  const target = route.query.id
  if (target && !equipment.value && !status.value) {
    // 从设备页点击处置单号进来时，按处置单定位到对应设备。
    try {
      const payload = await listHandovers()
      const matched = payload.items.find((item) => String(item.id) === String(target))
      if (matched) filters.equipment = String(matched['设备编号'] || '')
    } catch {
      /* 定位失败不影响常规列表 */
    }
  }
  try {
    const payload = await listHandovers(filters)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    message.value = error instanceof Error ? error.message : '回收处置单读取失败'
    messageOk.value = false
  }
}

onMounted(reload)
</script>
