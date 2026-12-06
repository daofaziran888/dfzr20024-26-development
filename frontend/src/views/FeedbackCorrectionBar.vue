<template>
  <section class="feedback-correction" data-testid="feedback-correction-bar">
    <div class="fcb-head">
      <h3>勘误任务领取与回执核销</h3>
      <p>编辑领取勘误任务后准备更正刊行；读者反馈页只凭<b>已实际生效</b>的更正刊行回执核销原任务，未发布的修订不会显示已处理。</p>
    </div>
    <div class="fcb-form">
      <label>
        <span>办理编辑</span>
        <input v-model="editor" data-testid="fcb-editor" placeholder="编辑姓名" />
      </label>
      <label class="fcb-receipt">
        <span>更正刊行回执编号</span>
        <input v-model="receiptNo" data-testid="fcb-receipt-no" placeholder="如 CPA-A-V2-F1" />
      </label>
      <button class="btn primary" type="button" data-testid="fcb-sync" :disabled="busy" @click="reload">
        同步核对勘误与公开版本
      </button>
    </div>

    <div v-if="notice" class="fcb-notice" :class="notice.kind" data-testid="fcb-notice">{{ notice.text }}</div>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>任务编号</th><th>古籍/页</th><th>反馈内容</th><th>状态/待办</th>
            <th>处理人</th><th>回执与核对</th><th>办理</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="`fcb-${item.feedback_id}`" :data-testid="`fcb-row-${item.feedback_id}`">
            <td><span class="fcb-task">{{ item.task_no }}</span></td>
            <td>{{ item.古籍编号 }}<template v-if="item.页号"> · 第{{ item.页号 }}页</template></td>
            <td class="fcb-text">{{ item.反馈内容 }}</td>
            <td>{{ item.status }}<span v-if="item.pending" class="fcb-pending">（处置待办）</span></td>
            <td>{{ item.处理人 || '—' }}</td>
            <td>
              <template v-if="item.receipt_no">
                {{ item.receipt_no }} ·
                <span :class="item.verified_against_public_version ? 'fcb-ok' : 'fcb-warn'">
                  {{ item.verified_against_public_version ? `已核对 ${item.published_version}` : item.todo_state }}
                </span>
              </template>
              <span v-else class="fcb-warn">{{ item.todo_state }}</span>
            </td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`fcb-claim-${item.feedback_id}`"
                :disabled="busy" @click="claim(item.feedback_id)">领取任务</button>
              <button class="link" type="button" :data-testid="`fcb-writeoff-${item.feedback_id}`"
                :disabled="busy || !(item.receipt_no || receiptNo.trim())"
                @click="writeOff(item.feedback_id)">按回执核销</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { claimFeedback, syncFeedback, writeOffFeedback, type CorrectionView } from '@/api/correction'

const editor = ref('王明')
const receiptNo = ref('')
const items = ref<CorrectionView[]>([])
const busy = ref(false)
const notice = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)

function showNotice(kind: 'ok' | 'err', text: string) {
  notice.value = { kind, text }
}

async function reload() {
  busy.value = true
  try {
    const data = await syncFeedback('BK-0001')
    items.value = data.items ?? []
    showNotice('ok', data.message || '已同步')
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '同步失败')
  } finally {
    busy.value = false
  }
}

async function claim(id: number) {
  busy.value = true
  try {
    const data = await claimFeedback(id, editor.value.trim())
    showNotice(data.ok ? 'ok' : 'err', data.message || '领取完成')
    await reload()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '领取失败')
  } finally {
    busy.value = false
  }
}

async function writeOff(id: number) {
  const no = receiptNo.value.trim()
  if (!no) {
    showNotice('err', '请先填写更正刊行回执编号')
    return
  }
  busy.value = true
  try {
    const data = await writeOffFeedback(id, no)
    showNotice(data.ok ? 'ok' : 'err', data.message || '核销完成')
    await reload()
  } catch (error) {
    showNotice('err', error instanceof Error ? error.message : '核销失败')
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void reload().catch((error) => showNotice('err', error instanceof Error ? error.message : '加载失败'))
})
</script>

<style scoped>
.feedback-correction {
  margin: 16px 0 24px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}
.fcb-head h3 { margin: 0 0 4px; font-size: 16px; color: #163e32; }
.fcb-head p { margin: 0 0 12px; font-size: 12.5px; color: var(--muted); line-height: 1.6; }
.fcb-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 12px; }
.fcb-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.fcb-form input { font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px 10px; min-width: 160px; }
.fcb-receipt { flex: 1; min-width: 240px; }
.fcb-notice { border-radius: 8px; padding: 8px 12px; font-size: 13px; margin-bottom: 10px; line-height: 1.5; }
.fcb-notice.ok { background: #e7f4ec; color: #1d6b43; border: 1px solid #bfe3cd; }
.fcb-notice.err { background: #fdeceb; color: #b42318; border: 1px solid #f5c6c2; }
.fcb-task { font-family: 'IBM Plex Mono', monospace; font-weight: 700; color: #175849; background: #e6ede7; border-radius: 4px; padding: 1px 6px; }
.fcb-text { min-width: 220px; max-width: 380px; }
.fcb-pending { color: #9a5b06; }
.fcb-ok { color: #1d6b43; font-weight: 600; }
.fcb-warn { color: #9a5b06; font-weight: 600; }
</style>
