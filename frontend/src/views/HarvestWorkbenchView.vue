<template>
  <section class="page" data-module="harvest">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">{{ meta.metrics[0] }}</span>
        <strong class="stat-value">{{ total }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">{{ meta.metrics[1] }}</span>
        <strong class="stat-value">{{ pendingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">{{ meta.metrics[2] }}</span>
        <strong class="stat-value">{{ confirmedCount }}</strong>
      </article>
    </div>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>来源核验 / 可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>
            <span :class="['status-pill', `pill-${row.status}`]">{{ row.status }}</span>
          </td>
          <td class="row-actions">
            <button class="link" type="button" :data-testid="`verify-${row.id}`" @click="openVerify(row)">
              来源核验
            </button>
            <button
              v-for="action in confirmActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="row.status !== '已撤回' && row.status !== '已确认'"
              class="link"
              type="button"
              @click="runAction('撤回记录', row)"
            >
              撤回记录
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">暂无收获批次</td>
        </tr>
      </tbody>
    </table></div>

    <!-- 来源核验弹窗：说明选中的 Q 号能否用于本次确认、待办由谁继续核查 -->
    <div v-if="verifyRow" class="modal-backdrop" data-testid="verify-modal">
      <div class="modal">
        <h3>投苗来源核验 · {{ verifyRow['养殖区'] }}</h3>
        <div v-if="verdict" class="verdict-box" :class="verdict.usable ? 'verdict-ok' : 'verdict-blocked'">
          <p class="verdict-title">
            <strong>{{ verdict.usable ? '✅ 可用于本次确认' : '⛔ 暂不能确认收获' }}</strong>
          </p>
          <dl class="verdict-grid">
            <template v-if="verdict.basis_no">
              <dt>海域投苗依据号</dt><dd>{{ verdict.basis_no }}</dd>
              <dt>检疫编号</dt><dd>{{ verdict.quarantine_no || '—' }}</dd>
              <dt>来源苗场</dt><dd>{{ verdict.source_farm || '—' }}</dd>
              <dt>原海域编号</dt><dd>{{ verdict.origin_zone || '—' }}</dd>
              <dt>存活预估</dt><dd>{{ verdict.survival_rate || '—' }}</dd>
              <dt>出塘预测</dt><dd>{{ verdict.estimated_spec || '—' }}</dd>
            </template>
            <dt v-else>原因</dt><dd>{{ verdict.reason }}</dd>
          </dl>
          <p v-if="verdict.message" class="verdict-message">{{ verdict.message }}</p>
          <div v-if="verdict.transfer" class="transfer-box">
            <p><strong>转区核验待办：</strong>{{ verdict.transfer['转区依据号'] }}</p>
            <p>原海域 {{ verdict.transfer['原海域编号'] }} → 转入海域 {{ verdict.transfer['转入海域编号'] }}</p>
            <p>点收海域：{{ verdict.transfer['点收海域编号'] || '回执未抵达' }}</p>
            <p>实际完成时刻：{{ verdict.transfer['实际完成时刻'] || '回执未抵达' }}</p>
            <p>核查责任人：{{ verdict.transfer['核验人'] }}</p>
            <p class="verdict-message">
              尚未完成的原确认请求由「{{ verdict.transfer['核验人'] }}」继续核查，
              旧区收获员在途确认暂停。
            </p>
          </div>
        </div>
        <div v-else class="verdict-box verdict-blocked">
          <p class="verdict-message">{{ verifyError || '来源判定读取中…' }}</p>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="verifyRow = null">关闭</button>
          <button
            v-if="verdict?.usable"
            class="btn primary"
            type="button"
            :disabled="confirming"
            @click="confirmFromVerify"
          >
            {{ confirming ? '提交中…' : `使用 ${verdict.basis_no} 确认收获` }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}<em v-if="field === '海域投苗依据号'">（留空则按来源判定自动带入）</em></span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="['收获日期','养殖区','出塘规格'].includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条收获批次，待确认 {{ pendingCount }} 条</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  fetchHarvestSource,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type Verdict = {
  usable: boolean
  reason: string
  message: string
  basis_no?: string
  quarantine_no?: string
  source_farm?: string
  origin_zone?: string
  survival_rate?: string
  estimated_spec?: string
  transfer?: Record<string, string>
}

const meta = moduleMeta('harvest')
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const showCreate = ref(false)
const creating = ref(false)
const confirming = ref(false)
const createValues = ref<Record<string, string>>({})
const verifyRow = ref<EntryRow | null>(null)
const verdict = ref<Verdict | null>(null)
const verifyError = ref('')

const pendingCount = computed(() => rows.value.filter((row) => row.status === '待确认').length)
const confirmedCount = computed(() => rows.value.filter((row) => row.status === '已确认').length)

function confirmActions(row: EntryRow): string[] {
  if (row.status === '草稿') return ['提交确认']
  if (row.status === '待确认') return ['提交收获批次']
  return []
}

async function openVerify(row: EntryRow) {
  verifyRow.value = row
  verdict.value = null
  verifyError.value = ''
  try {
    const payload = await fetchHarvestSource(String(row['养殖区'] ?? ''))
    verdict.value = payload.verdict as Verdict
  } catch (error) {
    verifyError.value = error instanceof Error ? error.message : '来源判定读取失败'
  }
}

async function confirmFromVerify() {
  if (!verifyRow.value || !verdict.value?.usable) return
  confirming.value = true
  errorMessage.value = ''
  try {
    // 收获端原有「提交收获批次」动作必须读取转区/来源依据，后端再次守卫
    const result = await applyAction(meta.key, Number(verifyRow.value.id), '提交收获批次')
    if (!result.ok) throw new Error(result.message)
    verifyRow.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认失败'
    // 刷新核验结论，让弹窗同步最新的转区/占用状态
    if (verifyRow.value) await openVerify(verifyRow.value)
  } finally {
    confirming.value = false
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, {})
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) {
      errorMessage.value = error instanceof Error ? error.message : '收获批次读取失败'
    }
  }
}

onMounted(reload)
</script>

<style scoped>
.status-pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
}
.pill-待确认 {
  background: #fef3c7;
  color: #92400e;
}
.pill-已确认 {
  background: #dcfce7;
  color: #166534;
}
.pill-草稿 {
  background: #f1f5f9;
  color: #475569;
}
.pill-已撤回 {
  background: #fee2e2;
  color: #991b1b;
}
.verdict-box {
  border-radius: 8px;
  padding: 12px 14px;
  margin: 12px 0;
}
.verdict-ok {
  background: #f0fdf4;
  border: 1px solid #86efac;
}
.verdict-blocked {
  background: #fffbeb;
  border: 1px solid #fcd34d;
}
.verdict-title {
  margin: 0 0 8px;
}
.verdict-grid {
  display: grid;
  grid-template-columns: 130px 1fr;
  gap: 4px 12px;
  margin: 0;
  font-size: 13px;
}
.verdict-grid dt {
  color: #64748b;
}
.verdict-grid dd {
  margin: 0;
}
.verdict-message {
  color: #92400e;
  font-size: 13px;
  margin: 10px 0 0;
}
.transfer-box {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #fcd34d;
  font-size: 13px;
}
.transfer-box p {
  margin: 4px 0;
}
.create-field em {
  color: #94a3b8;
  font-style: normal;
}
</style>
