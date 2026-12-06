<template>
  <section class="page" data-module="fry_transfer">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">转区单总数</span>
        <strong class="stat-value">{{ rows.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待核验转区单</span>
        <strong class="stat-value">{{ pendingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已核验改籍</span>
        <strong class="stat-value">{{ doneCount }}</strong>
      </article>
    </div>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">
            <span v-if="column === '预测结论'" class="prediction-cell">{{ row[column] || '—' }}</span>
            <span v-else>{{ row[column] ?? '—' }}</span>
          </td>
          <td>
            <span :class="['status-pill', `pill-${row.status}`]">{{ row.status }}</span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in availableActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="handleAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="canUploadReceipt(row)"
              class="link"
              type="button"
              :data-testid="`receipt-${row.id}`"
              @click="openReceipt(row)"
            >
              上传离线回执
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">暂无转区单</td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <p class="page-desc">鱼苗转区凭海域投苗依据号办理，依据号在改籍后保持不变。</p>
        <label v-for="field in createFieldList" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="requiredFields.includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="receiptTarget" class="modal-backdrop" data-testid="receipt-modal">
      <form class="modal" @submit.prevent="submitReceipt">
        <h3>上传水面交接回执</h3>
        <p class="page-desc">
          转区依据 {{ receiptTarget['转区依据号'] }}：苗场离线终端补传
          「交接前在哪个区完成点收」与「实际完成时刻」。
        </p>
        <label class="create-field">
          <span>点收海域编号（{{ receiptTarget['原海域编号'] }} 或 {{ receiptTarget['转入海域编号'] }}）</span>
          <input v-model="receiptForm.pointZone" data-testid="receipt-point-zone" required />
        </label>
        <label class="create-field">
          <span>实际完成时刻</span>
          <input v-model="receiptForm.finishedAt" data-testid="receipt-finished-at" placeholder="2026-12-06 08:45" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="receiptTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-receipt" type="submit" :disabled="creating">
            {{ creating ? '上传中…' : '上传回执' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ rows.length }} 条转区单，待核验 {{ pendingCount }} 条</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  uploadTransferReceipt,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const meta = moduleMeta('fry_transfer')
const rows = ref<EntryRow[]>([])
const errorMessage = ref('')
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const receiptTarget = ref<EntryRow | null>(null)
const receiptForm = ref({ pointZone: '', finishedAt: '' })

// 转区依据号由后端按日期自动发放，预测结论由后端同步，登记时不采集
const createFieldList = meta.fields.filter(
  (field) => !['转区依据号', '点收海域编号', '实际完成时刻', '核验人', '预测结论'].includes(field),
)
const requiredFields = ['海域投苗依据号', '原海域编号', '转入海域编号', '申请日期', '交接尾数']

const pendingCount = computed(
  () => rows.value.filter((row) => row.status === '待核验' || row.status === '草稿').length,
)
const doneCount = computed(() => rows.value.filter((row) => row.status === '已核验').length)

function availableActions(row: EntryRow): string[] {
  if (row.status === '草稿') return ['提交核验', '撤回记录']
  if (row.status === '待核验') return ['核验通过', '撤回记录']
  return []
}

function canUploadReceipt(row: EntryRow): boolean {
  return row.status === '草稿' || row.status === '待核验'
}

function openCreate() {
  createValues.value = Object.fromEntries(createFieldList.map((field) => [field, '']))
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

function openReceipt(row: EntryRow) {
  receiptTarget.value = row
  receiptForm.value = { pointZone: String(row['转入海域编号'] ?? ''), finishedAt: '' }
  errorMessage.value = ''
}

async function submitReceipt() {
  if (!receiptTarget.value) return
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await uploadTransferReceipt(
      Number(receiptTarget.value.id),
      receiptForm.value.pointZone,
      receiptForm.value.finishedAt,
    )
    if (!result.ok) throw new Error(result.message)
    receiptTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执上传失败'
  } finally {
    creating.value = false
  }
}

async function handleAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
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
  } catch (error) {
    if (current === requestNumber) {
      errorMessage.value = error instanceof Error ? error.message : '转区单读取失败'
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
.pill-待核验 {
  background: #fef3c7;
  color: #92400e;
}
.pill-已核验 {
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
.prediction-cell {
  display: inline-block;
  max-width: 420px;
  font-size: 12px;
  color: #334155;
}
</style>
