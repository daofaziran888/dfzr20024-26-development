/** 更正刊行恢复相关接口封装：回执申请、原编号回查、中断恢复、补核、核销与待办。 */
import { request } from './client'

export type CorrectionView = Record<string, any>

async function postJson<T = CorrectionView>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const data = (await response.json()) as T & { ok?: boolean; message?: string }
  if (!response.ok) {
    throw new Error(data.message ?? `接口返回 ${response.status}`)
  }
  return data
}

async function getJson<T = CorrectionView>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}，数据未更新`)
  return (await response.json()) as T
}

/** 选定数字版本确认更正刊行，生成可重启回查的更正刊行回执。 */
export function createCorrection(payload: Record<string, unknown>) {
  return postJson('/api/publish/corrections', payload)
}

/** 用原刊行申请编号取回回执的真实持久化结果。 */
export function getCorrectionReceipt(no: string) {
  return getJson(`/api/publish/corrections/${encodeURIComponent(no)}`)
}

export function listCorrections(bookNo?: string) {
  const query = bookNo ? `?古籍编号=${encodeURIComponent(bookNo)}` : ''
  return getJson<{ items: CorrectionView[]; total: number }>(`/api/publish/corrections${query}`)
}

/** 执行刊行生效；fault 可用于演练刊行期间中断。 */
export function executeCorrection(no: string, payload: Record<string, unknown> = {}) {
  return postJson(`/api/publish/corrections/${encodeURIComponent(no)}/execute`, payload)
}

/** 重启后恢复：核对真实产物并幂等完成唯一一次刊行。 */
export function recoverCorrection(no: string, payload: Record<string, unknown> = {}) {
  return postJson(`/api/publish/corrections/${encodeURIComponent(no)}/recover`, payload)
}

/** 在原待刊行轮次补核新到达的勘误（轮次关闭后会被拒绝并生成下一轮待办）。 */
export function supplementCorrection(no: string, feedbackIds: Array<number | string>) {
  return postJson(`/api/publish/corrections/${encodeURIComponent(no)}/supplement`, {
    feedback_ids: feedbackIds,
  })
}

export function listPublicationTodos(bookNo?: string) {
  const query = bookNo ? `?古籍编号=${encodeURIComponent(bookNo)}` : ''
  return getJson<{ items: CorrectionView[]; total: number }>(`/api/publish/todos${query}`)
}

export function syncFeedback(bookNo = 'BK-0001') {
  return getJson(`/api/publish/sync?古籍编号=${encodeURIComponent(bookNo)}`)
}

/** 读者反馈页根据更正刊行回执核销原勘误任务。 */
export function writeOffFeedback(feedbackId: number, applicationNo: string) {
  return postJson(`/api/feedback/${feedbackId}/write-off`, { application_no: applicationNo })
}

export function claimFeedback(feedbackId: number, editor: string) {
  return postJson(`/api/feedback/${feedbackId}/claim`, { editor })
}
