<template>
  <section class="correction-console" data-testid="correction-console">
    <div class="cc-grid">
      <!-- 左：发起更正刊行 -->
      <article class="cc-card" data-testid="create-correction-card">
        <header class="cc-card-head">
          <h3>更正版刊行 · 发起回执</h3>
          <p>选定已公开数字版本与采用的勘误事项，确认后生成可重启回查的更正刊行回执；V1 等已公开版本不会被改写。</p>
        </header>

        <label class="cc-field">
          <span>选定数字版本（来源版本）</span>
          <select v-model="sourceId" data-testid="source-version-select" @change="onSourceChange">
            <option :value="null" disabled>请选择数字版本</option>
            <option v-for="row in publishRows" :key="String(row.id)" :value="Number(row.id)">
              {{ row['古籍编号'] }} · {{ versionLabel(row) }} · {{ row['开放范围'] }} · {{ row.status }}
            </option>
          </select>
        </label>

        <label class="cc-field">
          <span>实际开放范围（每个版本必留存）</span>
          <input v-model="scope" data-testid="correction-scope" placeholder="例如：馆内阅览 / 全网公开" />
        </label>

        <div class="cc-row">
          <label class="cc-field cc-flex">
            <span>办理编辑</span>
            <input v-model="editor" data-testid="correction-editor" placeholder="编辑姓名" />
          </label>
          <label class="cc-field cc-flex">
            <span>原刊行申请编号（可留空自动生成）</span>
            <input v-model="applicationNo" data-testid="application-no-input" placeholder="如 CPA-V2-F1" />
          </label>
        </div>

        <div class="cc-field">
          <span>采用的勘误事项（可多选，对应 F1/F2…）</span>
          <div class="cc-errata-list" data-testid="errata-picker">
            <label v-for="fb in feedbackRows" :key="String(fb.id)" class="cc-check">
              <input
                type="checkbox"
                :value="Number(fb.id)"
                :checked="selectedErrata.includes(Number(fb.id))"
                :data-testid="`errata-check-${fb.id}`"
                @change="toggleErrata(Number(fb.id))"
              />
              <span class="cc-task-no">{{ taskNo(fb) }}</span>
              <span class="cc-errata-text">{{ fb['反馈内容'] }}</span>
              <em class="cc-errata-status">{{ fb.status }}</em>
            </label>
          </div>
        </div>

        <div class="cc-actions">
          <button class="btn primary" type="button" data-testid="create-correction" :disabled="busy" @click="createCorrectionFlow">
            {{ busy ? '办理中…' : '确认更正刊行，生成回执' }}
          </button>
          <button class="btn" type="button" data-testid="reload-console" @click="loadAll">刷新</button>
        </div>
      </article>

      <!-- 右：回执回查与办理 -->
      <article class="cc-card" data-testid="receipt-card">
        <header class="cc-card-head">
          <h3>回执回查 · 中断恢复</h3>
          <p>用原刊行申请编号重新进入，系统返回真实结果；同一编号重复办理不会多发布一轮。</p>
        </header>

        <div class="cc-query">
          <input
            v-model="receiptNoInput"
            data-testid="receipt-query-input"
            placeholder="输入原刊行申请编号 / 回执编号"
            @keyup.enter="queryReceipt"
          />
          <button class="btn primary" type="button" data-testid="query-receipt" :disabled="busy" @click="queryReceipt">
            按原编号回查
          </button>
        </div>

        <div v-if="notice" class="cc-notice" :class="notice.kind" data-testid="console-notice">{{ notice.text }}</div>

        <div v-if="receipt" class="cc-receipt" data-testid="receipt-detail">
          <div class="cc-receipt-title">
            <strong data-testid="receipt-no">{{ receipt.application_no }}</strong>
            <span class="cc-badge" :class="statusClass(receipt.status)" data-testid="receipt-status">{{ receipt.status }}</span>
          </div>
          <dl class="cc-meta">
            <dt>来源版本</dt><dd>{{ receipt.source_version_label }}（id={{ receipt.source_version_id }}）</dd>
            <dt>目标版本</dt><dd>{{ receipt.target_version_label }}<template v-if="receipt.publish_version"> → 已生成版本 id={{ receipt.publish_version.id }}</template></dd>
            <dt>实际开放范围</dt><dd>{{ receipt.scope }}</dd>
            <dt>提交时间</dt><dd>{{ receipt.submitted_at }}</dd>
            <dt>办理编辑</dt><dd>{{ receipt.editor }}</dd>
            <dt>生效时间</dt><dd>{{ receipt.published_at || '尚未生效' }}</dd>
          </dl>

          <div class="cc-writeoffs">
            <div v-for="w in receipt.writeoffs || []" :key="w.feedback_id" class="cc-writeoff" :data-testid="`writeoff-${w.feedback_id}`">
              <span class="cc-task-no">{{ w.task_no }}</span>
              <span>{{ w.written_off ? '已凭回执核销' : '待刊行核销' }}</span>
              <em v-if="w.published_version">（{{ w.published_version }}）</em>
            </div>
          </div>

          <div class="cc-actions">
            <button class="btn primary" type="button" data-testid="execute-publish" :disabled="busy || receipt.status === '已刊行'" @click="runExecute(false)">
              执行刊行生效
            </button>
            <button class="btn" type="button" data-testid="simulate-interrupt" :disabled="busy || receipt.status === '已刊行'" @click="runExecute(true)">
              演练刊行中断
            </button>
            <button class="btn" type="button" data-testid="recover-publish" :disabled="busy" @click="runRecover">
              重启恢复 / 核对
            </button>
          </div>

          <div v-if="receipt.supplement_allowed" class="cc-supplement">
            <p class="cc-subtitle">原待刊行轮次仍在途：可把新到达的勘误补核进本轮</p>
            <div class="cc-errata-list">
              <label v-for="fb in supplementCandidates" :key="String(fb.id)" class="cc-check">
                <input type="checkbox" :value="Number(fb.id)" :checked="supplementPick.includes(Number(fb.id))"
                  @change="toggleSupplement(Number(fb.id))" />
                <span class="cc-task-no">{{ taskNo(fb) }}</span>
                <span class="cc-errata-text">{{ fb['反馈内容'] }}</span>
              </label>
            </div>
            <button class="btn" type="button" data-testid="supplement-confirm" :disabled="busy || !supplementPick.length" @click="runSupplement">
              补核确认并加入原轮次
            </button>
          </div>
          <p v-else-if="receipt.status === '已刊行'" class="cc-hint" data-testid="round-closed-hint">
            原轮次已刊行关闭：新勘误不能补入本回执，需取得独立的下一轮刊行待办（见下方待办清单）。
          </p>

          <details class="cc-history">
            <summary>办理流水（中断/重启可追溯）</summary>
            <ol>
              <li v-for="(h, i) in receipt.history || []" :key="i">
                <time>{{ h.at }}</time> <b>{{ h.status }}</b> — {{ h.detail }}
              </li>
            </ol>
          </details>
        </div>

        <div v-else class="cc-empty">输入回执编号后回查；或在左侧发起一笔更正刊行。</div>
      </article>
    </div>

    <!-- 待办与同步 -->
    <article class="cc-card cc-full" data-testid="todo-sync-card">
      <header class="cc-card-head">
        <h3>反馈待办 ↔ 已持久化公开版本同步</h3>
        <p>未实际发布的修订不会显示已处理；每条勘误都可核对其回执与实际公开版本。</p>
      </header>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>勘误任务</th><th>古籍/页</th><th>反馈内容</th><th>反馈状态</th>
              <th>轮次状态</th><th>核对结果</th><th>回执</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in syncItems" :key="`sync-${item.feedback_id}`" :data-testid="`sync-row-${item.feedback_id}`">
              <td><span class="cc-task-no">{{ item.task_no }}</span></td>
              <td>{{ item.古籍编号 }}<template v-if="item.页号"> · 第{{ item.页号 }}页</template></td>
              <td class="cc-cell-text">{{ item.反馈内容 }}</td>
              <td>{{ item.status }}<span v-if="item.pending" class="cc-pending">（待办）</span></td>
              <td>{{ item.round_status || '—' }}</td>
              <td>
                <span :class="item.verified_against_public_version ? 'cc-ok' : 'cc-warn'">
                  {{ item.verified_against_public_version ? '已核对实际版本' : item.todo_state }}
                </span>
              </td>
              <td>{{ item.receipt_no || '—' }}</td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`sync-writeoff-${item.feedback_id}`"
                  :disabled="busy || !item.receipt_no" @click="writeOff(item.feedback_id, item.receipt_no)">
                  按回执核销
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <h4 class="cc-subtitle">独立刊行待办（下一轮）</h4>
      <ul class="cc-todo-list" data-testid="todo-list">
        <li v-for="t in todos" :key="t.todo_no" :data-testid="`todo-${t.todo_no}`">
          <span class="cc-task-no">{{ t.todo_no }}</span>
          {{ t.book_no }} · 第{{ t.round }}轮 {{ t.target_version_label }} ·
          勘误 {{ (t.tasks || []).map((x: any) => x.task_no).join('、') || (t.feedback_ids || []).join(',') }} ·
          <span :class="t.status === '待刊行' ? 'cc-warn' : 'cc-ok'">{{ t.status }}</span>
          <em>{{ t.reason }}</em>
        </li>
        <li v-if="!todos.length" class="cc-empty">暂无刊行待办</li>
      </ul>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  createCorrection,
  executeCorrection,
  getCorrectionReceipt,
  listCorrections,
  listPublicationTodos,
  recoverCorrection,
  supplementCorrection,
  syncFeedback,
  writeOffFeedback,
  type CorrectionView,
} from '@/api/correction'

const publishRows = ref<CorrectionView[]>([])
const feedbackRows = ref<CorrectionView[]>([])
const corrections = ref<CorrectionView[]>([])
const todos = ref<CorrectionView[]>([])
const syncItems = ref<CorrectionView[]>([])
const receipt = ref<CorrectionView | null>(null)

const sourceId = ref<number | null>(1)
const scope = ref('馆内阅览')
const editor = ref('王明')
const applicationNo = ref('')
const receiptNoInput = ref('')
const selectedErrata = ref<number[]>([1])
const supplementPick = ref<number[]>([])
const busy = ref(false)
const notice = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)

const adoptedIds = computed<number[]>(() =>
  ((receipt.value?.adopted_feedback_union as number[] | undefined) ??
    ((receipt.value?.adopted_feedback_ids as number[] | undefined) ?? [])).map(Number),
)

const supplementCandidates = computed<CorrectionView[]>(() =>
  feedbackRows.value.filter((fb) => !adoptedIds.value.includes(Number(fb.id))),
)

function taskNo(row: CorrectionView): string {
  return String(row['任务编号'] || `F${row.id}`)
}

function versionLabel(row: CorrectionView): string {
  return String(row.version_no || row['版本号'] || `V${row.id}`)
}

function statusClass(status: string): string {
  if (status === '已刊行') return 'badge-published'
  if (status === '刊行中') return 'badge-publishing'
  if (status === '已受理') return 'badge-accepted'
  if (status === '已撤回') return 'badge-withdrawn'
  return 'badge-other'
}

function showNotice(kind: 'ok' | 'err', text: string) {
  notice.value = { kind, text }
}

async function loadAll() {
  const [pub, fb, corr, todo, sync] = await Promise.all([
    listEntries('publish', {}),
    listEntries('feedback', {}),
    listCorrections(),
    listPublicationTodos(),
    syncFeedback('BK-0001'),
  ])
  publishRows.value = pub.items as unknown as CorrectionView[]
  feedbackRows.value = fb.items as unknown as CorrectionView[]
  corrections.value = corr.items
  todos.value = todo.items
  syncItems.value = sync.items ?? []
  if (sourceId.value == null && publishRows.value.length) {
    sourceId.value = Number(publishRows.value[0].id)
  }
  if (!scope.value && sourceRow.value) scope.value = String(sourceRow.value['开放范围'] || '')
}

const sourceRow = computed<CorrectionView | null>(
  () => publishRows.value.find((r) => Number(r.id) === Number(sourceId.value)) ?? null,
)

function onSourceChange() {
  if (sourceRow.value) scope.value = String(sourceRow.value['开放范围'] || scope.value)
}

function toggleErrata(id: number) {
  const idx = selectedErrata.value.indexOf(id)
  if (idx >= 0) selectedErrata.value.splice(idx, 1)
  else selectedErrata.value.push(id)
}

function toggleSupplement(id: number) {
  const idx = supplementPick.value.indexOf(id)
  if (idx >= 0) supplementPick.value.splice(idx, 1)
  else supplementPick.value.push(id)
}

async function queryReceipt() {
  const no = receiptNoInput.value.trim()
  if (!no) {
    showNotice('err', '请输入原刊行申请编号')
    return
  }
  busy.value = true
  try {
    const data = await getCorrectionReceipt(no)
    if (!data.ok) {
      receipt.value = null
      showNotice('err', data.message || '未找到回执')
    } else {
      receipt.value = data
      showNotice('ok', data.message || '已取回回执真实结果')
    }
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '回查失败')
  } finally {
    busy.value = false
  }
}

async function createCorrectionFlow() {
  if (sourceId.value == null) {
    showNotice('err', '请先选定要更正的数字版本')
    return
  }
  if (!selectedErrata.value.length) {
    showNotice('err', '请至少选择一条采用的勘误事项')
    return
  }
  busy.value = true
  notice.value = null
  try {
    const payload: Record<string, unknown> = {
      source_version_id: sourceId.value,
      feedback_ids: selectedErrata.value,
      scope: scope.value,
      editor: editor.value,
    }
    if (applicationNo.value.trim()) payload.application_no = applicationNo.value.trim()
    const data = await createCorrection(payload)
    if (!data.ok) {
      showNotice('err', data.message || '创建更正刊行失败')
      return
    }
    receipt.value = data
    receiptNoInput.value = String(data.application_no || '')
    applicationNo.value = ''
    showNotice('ok', data.message || '更正刊行回执已生成')
    await loadAll()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '创建失败')
  } finally {
    busy.value = false
  }
}

async function runExecute(interrupt: boolean) {
  const no = String(receipt.value?.application_no || receiptNoInput.value.trim())
  if (!no) return
  busy.value = true
  try {
    const data = await executeCorrection(no, interrupt ? { fault: 'before_commit' } : {})
    receipt.value = data
    receiptNoInput.value = no
    showNotice(data.ok ? 'ok' : 'err', data.message || '刊行操作完成')
    await loadAll()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '刊行失败')
  } finally {
    busy.value = false
  }
}

async function runRecover() {
  const no = String(receipt.value?.application_no || receiptNoInput.value.trim())
  if (!no) return
  busy.value = true
  try {
    const data = await recoverCorrection(no, {})
    receipt.value = data
    receiptNoInput.value = no
    showNotice(data.ok ? 'ok' : 'err', data.message || '恢复完成')
    await loadAll()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '恢复失败')
  } finally {
    busy.value = false
  }
}

async function runSupplement() {
  const no = String(receipt.value?.application_no || '')
  if (!no || !supplementPick.value.length) return
  busy.value = true
  try {
    const data = await supplementCorrection(no, supplementPick.value)
    receipt.value = data
    showNotice(data.ok ? 'ok' : 'err', data.message || '补核完成')
    supplementPick.value = []
    await loadAll()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '补核失败')
  } finally {
    busy.value = false
  }
}

async function writeOff(feedbackId: number, no: string) {
  busy.value = true
  try {
    const data = await writeOffFeedback(feedbackId, no)
    showNotice(data.ok ? 'ok' : 'err', data.message || '核销完成')
    await loadAll()
    if (receipt.value?.application_no === no) {
      receipt.value = await getCorrectionReceipt(no)
    }
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '核销失败')
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void loadAll().catch((error) =>
    showNotice('err', error instanceof Error ? error.message : '控制台数据加载失败'),
  )
})

// 供模板中 corrections 列表未来扩展使用
void corrections
</script>

<style scoped>
.correction-console {
  margin: 16px 0 24px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.cc-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: 14px;
}
@media (max-width: 1100px) {
  .cc-grid { grid-template-columns: 1fr; }
}
.cc-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}
.cc-full { width: 100%; }
.cc-card-head h3 { margin: 0 0 4px; font-size: 16px; color: #163e32; }
.cc-card-head p { margin: 0 0 12px; font-size: 12.5px; color: var(--muted); line-height: 1.6; }
.cc-field { display: flex; flex-direction: column; gap: 5px; margin-bottom: 12px; font-size: 13px; }
.cc-field > span { color: var(--muted); font-size: 12px; }
.cc-field input, .cc-field select, .cc-query input {
  font: inherit;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px 10px;
  background: #fff;
  min-width: 0;
}
.cc-row { display: flex; gap: 12px; }
.cc-flex { flex: 1; }
.cc-errata-list {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px;
  max-height: 190px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: #fafcf9;
}
.cc-check { display: flex; align-items: center; gap: 8px; font-size: 12.5px; cursor: pointer; }
.cc-check input { min-height: auto; }
.cc-task-no {
  font-family: 'IBM Plex Mono', monospace;
  font-weight: 700;
  color: #175849;
  background: #e6ede7;
  border-radius: 4px;
  padding: 1px 6px;
  white-space: nowrap;
}
.cc-errata-text { flex: 1; min-width: 0; }
.cc-errata-status { color: var(--muted); font-style: normal; white-space: nowrap; }
.cc-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.cc-query { display: flex; gap: 8px; margin-bottom: 10px; }
.cc-query input { flex: 1; }
.cc-notice { border-radius: 8px; padding: 8px 12px; font-size: 13px; margin-bottom: 10px; line-height: 1.5; }
.cc-notice.ok { background: #e7f4ec; color: #1d6b43; border: 1px solid #bfe3cd; }
.cc-notice.err { background: #fdeceb; color: #b42318; border: 1px solid #f5c6c2; }
.cc-receipt { border-top: 1px dashed var(--border); padding-top: 12px; }
.cc-receipt-title { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.cc-receipt-title strong { font-family: 'IBM Plex Mono', monospace; font-size: 14px; word-break: break-all; }
.cc-badge { font-size: 12px; padding: 2px 10px; border-radius: 999px; border: 1px solid transparent; white-space: nowrap; }
.badge-published { background: #e7f4ec; color: #1d6b43; border-color: #bfe3cd; }
.badge-publishing { background: #fff4e0; color: #9a5b06; border-color: #f3d9a8; }
.badge-accepted { background: #e8f0fe; color: #1f4fb0; border-color: #c4d6f7; }
.badge-withdrawn { background: #f1f3f5; color: #5b6572; border-color: #d8dee6; }
.badge-other { background: #f1f3f5; color: #5b6572; }
.cc-meta { display: grid; grid-template-columns: 88px 1fr; gap: 4px 10px; margin: 0 0 10px; font-size: 12.5px; }
.cc-meta dt { color: var(--muted); }
.cc-meta dd { margin: 0; word-break: break-all; }
.cc-writeoffs { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; font-size: 12.5px; }
.cc-writeoff { display: flex; align-items: center; gap: 8px; }
.cc-writeoff em { color: var(--muted); font-style: normal; }
.cc-supplement { margin-top: 12px; border-top: 1px dashed var(--border); padding-top: 10px; }
.cc-subtitle { font-size: 13px; font-weight: 700; color: #344e40; margin: 8px 0; }
.cc-supplement .cc-errata-list { margin-bottom: 8px; max-height: 150px; }
.cc-hint { font-size: 12.5px; color: #9a5b06; background: #fff4e0; border-radius: 8px; padding: 8px 10px; line-height: 1.6; }
.cc-history { margin-top: 12px; font-size: 12px; color: var(--muted); }
.cc-history ol { margin: 8px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; }
.cc-history time { font-family: 'IBM Plex Mono', monospace; margin-right: 6px; }
.cc-empty { color: var(--muted); font-size: 13px; padding: 18px 4px; }
.cc-cell-text { min-width: 220px; max-width: 360px; }
.cc-pending { color: #9a5b06; }
.cc-ok { color: #1d6b43; font-weight: 600; }
.cc-warn { color: #9a5b06; font-weight: 600; }
.cc-todo-list { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; }
.cc-todo-list li { background: #fafcf9; border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.cc-todo-list em { color: var(--muted); font-style: normal; width: 100%; }
</style>
