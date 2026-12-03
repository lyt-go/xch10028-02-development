<template>
  <section class="page reshoot-console" data-testid="reshoot-console">
    <header class="page-head">
      <div>
        <h2>现场补拍派工台</h2>
        <p class="page-desc">
          遗迹记录员从照片清单的角度缺项签发补拍派工单（BP），摄影师凭原领取号（LQ）领工；
          资料员可补报旧底片（JJ 交件号）并核准比例尺；归档接口以派工单关联照片与领用人，
          一张派工单只保留一份生效成果，未采用底片按交件号查回并结案。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="reshoot-refresh" type="button" :disabled="busy" @click="reloadAll">刷新</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">派工单总数</span><strong class="stat-value">{{ orders.length }}</strong></article>
      <article class="stat-card"><span class="stat-label">缺件中</span><strong class="stat-value warn">{{ missingCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">已归档</span><strong class="stat-value ok">{{ archivedCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">底片交件</span><strong class="stat-value">{{ submissions.length }}</strong></article>
    </div>

    <p v-if="message" class="console-message" :class="message.kind === 'ok' ? 'msg-ok' : 'msg-err'" role="alert" data-testid="reshoot-message">
      {{ message.text }}
    </p>

    <div class="console-grid">
      <!-- 左列：从缺项发单 + 工单列表 -->
      <div class="console-col">
        <section class="panel">
          <h3>① 从缺项签发派工单</h3>
          <form class="mini-form" @submit.prevent="issueOrder">
            <label><span>派工单编号（留空自动生成）</span><input v-model="issueForm.orderNo" data-testid="issue-order-no" placeholder="如 BP-77" /></label>
            <label><span>遗迹编号</span><input v-model="issueForm.feature" data-testid="issue-feature" /></label>
            <label><span>所属探方（同号遗迹必填）</span><input v-model="issueForm.trench" data-testid="issue-trench" /></label>
            <label><span>缺失视图 / 角度</span><input v-model="issueForm.view" data-testid="issue-view" /></label>
            <label><span>记录员</span><input v-model="issueForm.recorder" data-testid="issue-recorder" /></label>
            <button class="btn primary" data-testid="reshoot-issue" type="submit" :disabled="busy">签发派工单</button>
          </form>
        </section>

        <section class="panel">
          <h3>② 派工单列表</h3>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr><th>工单</th><th>遗迹@探方</th><th>视图</th><th>状态</th><th>缺件</th><th>领取人 / 领取号</th><th>生效交件</th></tr>
              </thead>
              <tbody>
                <tr v-for="o in orders" :key="o.id" :data-testid="`reshoot-order-${o.派工单编号}`"
                    :class="{ selected: o.派工单编号 === selectedNo }" @click="selectOrder(o.派工单编号)">
                  <td class="code-cell">{{ o.派工单编号 }}</td>
                  <td>{{ o.遗迹编号 }}@{{ o.所属探方 }}</td>
                  <td>{{ o.补拍视图 }}</td>
                  <td><span class="badge" :class="statusClass(o.status)">{{ o.status }}</span></td>
                  <td><span :class="o.缺件状态 === '缺件' ? 'tag-missing' : 'tag-filled'">{{ o.缺件状态 }}</span></td>
                  <td>
                    <div>{{ o.领取人 || '—' }}</div>
                    <div class="muted small">{{ o.领取号 || '未领取' }}</div>
                  </td>
                  <td>{{ o.生效交件号 || '—' }}</td>
                </tr>
                <tr v-if="!orders.length"><td colspan="7" class="empty-state">暂无派工单</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- 右列：选中工单工作台 -->
      <div class="console-col wide" v-if="order">
        <section class="panel" data-testid="order-workspace">
          <div class="panel-head">
            <h3>③ 工单 {{ order.派工单编号 }} 工作台</h3>
            <div class="panel-actions">
              <button class="btn" type="button" data-testid="reconcile-refresh" @click="loadReconcile">对照档案与回执</button>
              <button class="btn" type="button" data-testid="close-order" :disabled="order.status !== '已归档'" @click="closeOrder">领取人关闭工单</button>
            </div>
          </div>
          <dl class="kv-grid">
            <dt>目标</dt><dd>{{ order.遗迹编号 }} @ {{ order.所属探方 }} · {{ order.遗迹部位 }} · {{ order.补拍视图 }}</dd>
            <dt>记录员</dt><dd>{{ order.记录员 }}（{{ order.发起日期 }} 签发）</dd>
            <dt>领取</dt><dd>{{ order.领取人 || '待领取' }} <span class="muted">{{ order.领取号 }}</span>（{{ order.领取时间 || '—' }}）</dd>
            <dt>交接状态</dt><dd>{{ order.交接状态 }} ｜ 缺件：{{ order.缺件状态 }} ｜ 归档照片：{{ order.归档照片号 || '—' }}</dd>
          </dl>

          <!-- 领取 -->
          <div class="work-block">
            <h4>领取 / 原领取号重开</h4>
            <div class="inline-form">
              <input v-model="claimForm.person" placeholder="领取人（摄影师姓名/角色）" data-testid="claim-person" />
              <button class="btn primary" type="button" data-testid="claim-submit" @click="claimOrder">领取派工</button>
            </div>
            <div class="inline-form claim-lookup">
              <input v-model="claimLookup" placeholder="输入原领取号，如 LQ-BP-42-01" data-testid="claim-lookup" />
              <button class="btn" type="button" data-testid="claim-reopen" @click="reopenClaim">重新打开领取号</button>
            </div>
            <div v-if="claimResult" class="claim-result" data-testid="claim-result">
              <template v-if="claimResult.archived">
                <p class="ok-line">✔ 实际采用的归档照片：{{ claimResult.adopted_photo?.存储位置 }}</p>
                <p class="muted small">照片号 {{ claimResult.adopted_photo?.id }} ｜ 交件号 {{ claimResult.adopted_submission?.交件号 }} ｜
                  比例尺 {{ claimResult.adopted_photo?.比例尺 }} ｜ 拍摄人 {{ claimResult.adopted_photo?.拍摄人 }}</p>
              </template>
              <template v-else>
                <p class="warn-line">✗ 暂取不到归档照片：{{ claimResult.qualification_reason || claimResult.message }}</p>
              </template>
              <p v-if="claimResult.delivery_qualification && claimResult.delivery_qualification.reason
                   && claimResult.archived" class="muted small">资格说明：{{ claimResult.delivery_qualification.reason }}</p>
            </div>
          </div>

          <!-- 交件列表与动作 -->
          <div class="work-block">
            <h4>底片交件与回执（一件一交件号）</h4>
            <div class="table-scroll">
              <table class="data-table">
                <thead>
                  <tr><th>交件号</th><th>交件人/角色</th><th>类型</th><th>角度</th><th>比例尺</th><th>比例核准</th><th>采用/闭环</th><th>操作</th></tr>
                </thead>
                <tbody>
                  <tr v-for="s in detailSubmissions" :key="s.id" :data-testid="`sub-${s.交件号}`">
                    <td class="code-cell">{{ s.交件号 }}</td>
                    <td>{{ s.交件人 }}<div class="muted small">{{ s.交件人角色 }}</div></td>
                    <td>{{ s.底片类型 }}</td>
                    <td>{{ s.拍摄角度 }}</td>
                    <td>{{ s.比例尺 || '—' }}</td>
                    <td><span :class="s.比例核准 ? 'tag-filled' : 'tag-missing'">{{ s.比例核准 ? '已核准' : '未核准' }}</span></td>
                    <td>{{ s.采用状态 }} / {{ s.闭环状态 }}</td>
                    <td class="row-actions">
                      <button v-if="!s.比例核准 && s.采用状态 !== '已采用'" class="link" type="button"
                              :data-testid="`verify-${s.交件号}`" @click="verifyScale(s)">核准比例</button>
                      <button v-if="s.采用状态 !== '已采用' && s.闭环状态 !== '已结案'" class="link" type="button"
                              :data-testid="`close-sub-${s.交件号}`" @click="closeSubmission(s)">结案</button>
                      <span v-if="s.采用状态 === '已采用'" class="ok-text">已归档 {{ s.归档照片号 }}</span>
                    </td>
                  </tr>
                  <tr v-if="!detailSubmissions.length"><td colspan="8" class="empty-state">尚无交件</td></tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- 补报交件 -->
          <div class="work-block">
            <h4>资料员补报底片 / 登记交件</h4>
            <form class="mini-form grid-form" @submit.prevent="addSubmission">
              <label><span>交件人</span><input v-model="subForm.person" data-testid="sub-person" /></label>
              <label><span>角色</span><input v-model="subForm.role" /></label>
              <label><span>底片类型</span>
                <select v-model="subForm.kind"><option>旧底片</option><option>新拍照片</option><option>数字照片</option></select>
              </label>
              <label><span>拍摄角度</span><input v-model="subForm.angle" data-testid="sub-angle" /></label>
              <label><span>比例尺</span><input v-model="subForm.scale" data-testid="sub-scale" placeholder="如 1:50" /></label>
              <label class="check-label"><span>比例已核准</span><input type="checkbox" v-model="subForm.verified" data-testid="sub-verified" /></label>
              <button class="btn primary" type="submit" data-testid="submit-submission">登记交件并出具回执</button>
            </form>
          </div>

          <!-- 交回归档 -->
          <div class="work-block">
            <h4>原摄影师带工单交回合规新片（摄影归档接口）</h4>
            <form class="mini-form grid-form" @submit.prevent="deliver">
              <label><span>交片人</span><input v-model="deliverForm.person" data-testid="deliver-person" /></label>
              <label><span>引用既有交件号（留空=内联新片）</span><input v-model="deliverForm.subNo" data-testid="deliver-subno" placeholder="如 JJ-BP42-01" /></label>
              <label><span>拍摄角度</span><input v-model="deliverForm.angle" data-testid="deliver-angle" /></label>
              <label><span>比例尺</span><input v-model="deliverForm.scale" data-testid="deliver-scale" /></label>
              <label class="check-label"><span>比例已核准/随片核验</span><input type="checkbox" v-model="deliverForm.verified" data-testid="deliver-verified" /></label>
              <button class="btn primary" type="submit" data-testid="deliver-submit">交回并归档（唯一成果）</button>
            </form>
          </div>

          <!-- 事件日志 -->
          <div class="work-block" v-if="order.事件日志?.length">
            <h4>工单过程记录</h4>
            <ul class="event-log">
              <li v-for="(ev, idx) in order.事件日志" :key="idx"><span class="muted">{{ ev.时间 }}</span> · <b>{{ ev.动作 }}</b> · {{ ev.操作人 }}：{{ ev.说明 }}</li>
            </ul>
          </div>
        </section>

        <!-- 对照总览 -->
        <section class="panel" v-if="reconcile" data-testid="reconcile-panel">
          <h3>④ 遗迹档案完成结果 × 摄影归档两人回执 对照</h3>
          <p class="conclusion" data-testid="reconcile-conclusion">{{ reconcile.conclusion }}</p>
          <div class="result-grid">
            <div class="result-card">
              <h5>遗迹档案完成结果</h5>
              <dl class="kv-grid compact">
                <dt>补拍完成</dt><dd>{{ reconcile.feature_archive.完成结果.补拍完成状态 }}</dd>
                <dt>北壁垂直照片</dt><dd>{{ reconcile.feature_archive.完成结果.北壁垂直照片 }}</dd>
                <dt>交接状态</dt><dd>{{ reconcile.feature_archive.完成结果.交接状态 }}</dd>
                <dt>归档照片号</dt><dd>{{ reconcile.feature_archive.完成结果.归档照片号 || '—' }}</dd>
              </dl>
              <p v-if="reconcile.feature_archive.同号邻探方遗迹?.length" class="muted small">
                同号邻探方遗迹：{{ formatSameCode(reconcile.feature_archive.同号邻探方遗迹) }}
              </p>
            </div>
            <div class="result-card">
              <h5>唯一生效成果</h5>
              <template v-if="reconcile.adopted">
                <p>交件号 <b>{{ reconcile.adopted.交件号 }}</b> ｜ 照片 <b>{{ reconcile.adopted.归档照片号 }}</b></p>
                <p class="muted small">交件人 {{ reconcile.adopted.交件人 }} ｜ 归档回执 {{ reconcile.adopted.归档回执编号 }}</p>
              </template>
              <p v-else class="warn-line">尚无生效归档成果，工单保持缺件</p>
            </div>
          </div>
          <h5>两人的回执与收尾方式</h5>
          <div class="party-grid">
            <div v-for="p in reconcile.parties" :key="p.当事人" class="party-card" :data-testid="`party-${p.当事人}`">
              <div class="party-head"><b>{{ p.当事人 }}</b><span class="muted small">{{ p.角色 }}<template v-if="p.领取号"> · {{ p.领取号 }}</template></span></div>
              <ul class="party-items">
                <li v-for="it in p.交件" :key="it.交件号">
                  {{ it.交件号 }}（{{ it.底片类型 }} / {{ it.角度 }} / 比例{{ it.比例核准 ? '已核准' : '未核准' }}）
                  → <span :class="it.采用状态 === '已采用' ? 'ok-text' : 'warn-text'">{{ it.采用状态 }}·{{ it.闭环状态 }}</span>
                </li>
                <li v-if="!p.交件.length" class="muted">名下无交件</li>
              </ul>
              <p class="close-path">收尾：{{ p.结束方式 }}</p>
              <details v-if="p.回执?.length">
                <summary class="link">查看 {{ p.回执.length }} 张回执</summary>
                <ul class="receipt-list">
                  <li v-for="(rc, i) in p.回执" :key="i"><b>{{ rc.回执编号 }}</b>（{{ rc.回执类型 }}）{{ rc.出具时间 }}</li>
                </ul>
              </details>
            </div>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { request } from '@/api/client'

const orders = ref<any[]>([])
const submissions = ref<any[]>([])
const selectedNo = ref<string>('BP-42')
const detail = ref<any>(null)
const reconcile = ref<any>(null)
const claimResult = ref<any>(null)
const message = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)
const busy = ref(false)

const issueForm = reactive<Record<string, string>>({
  orderNo: '', feature: 'FEAT-0042', trench: 'TREN-0042', view: '北壁垂直照片', recorder: '研究员K',
})
const claimForm = reactive<Record<string, string>>({ person: '摄影师T' })
const claimLookup = ref('LQ-BP-42-01')
const subForm = reactive<Record<string, any>>({
  person: '资料员U', role: '资料员', kind: '旧底片', angle: '北壁垂直', scale: '1:50', verified: false,
})
const deliverForm = reactive<Record<string, any>>({
  person: '摄影师T', subNo: '', angle: '北壁垂直', scale: '1:50', verified: true,
})

const order = computed<any>(() => detail.value?.order || null)
const detailSubmissions = computed<any[]>(() => detail.value?.submissions || [])
const missingCount = computed(() => orders.value.filter((o) => o.缺件状态 === '缺件' && o.status !== '已关闭').length)
const archivedCount = computed(() => orders.value.filter((o) => o.status === '已归档' || o.status === '已关闭').length)

function flash(kind: 'ok' | 'err', text: string) {
  message.value = { kind, text }
}

async function api(path: string, body?: any): Promise<any> {
  const init: RequestInit = body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }
  const res = await request(path, init)
  const payload = await res.json().catch(() => ({}))
  if (!res.ok) {
    const text = payload?.detail || `接口返回 ${res.status}`
    return { ok: false, message: typeof text === 'string' ? text : JSON.stringify(text) }
  }
  return payload
}

async function reloadAll() {
  busy.value = true
  try {
    const [o, s] = await Promise.all([
      api('/api/reshoot/orders?size=200'),
      api('/api/reshoot/submissions?size=200'),
    ])
    orders.value = o.items || []
    submissions.value = s.items || []
    await loadDetail()
    await loadReconcile()
  } finally {
    busy.value = false
  }
}

async function selectOrder(no: string) {
  selectedNo.value = no
  claimResult.value = null
  await loadDetail()
  await loadReconcile()
}

async function loadDetail() {
  if (!selectedNo.value) return
  detail.value = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}`)
  if (detail.value?.order?.领取号) claimLookup.value = detail.value.order.领取号
  if (detail.value?.order?.领取人 && !claimForm.person) claimForm.person = detail.value.order.领取人
  if (detail.value?.order?.领取人) deliverForm.person = detail.value.order.领取人
  if (detail.value?.order?.补拍视图) deliverForm.angle = detail.value.order.拍摄角度 || detail.value.order.补拍视图
}

async function loadReconcile() {
  if (!selectedNo.value) return
  reconcile.value = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}/reconcile`)
}

async function issueOrder() {
  const r = await api('/api/reshoot/orders', {
    派工单编号: issueForm.orderNo || undefined,
    遗迹编号: issueForm.feature, 所属探方: issueForm.trench, 补拍视图: issueForm.view, 记录员: issueForm.recorder,
  })
  if (r.ok) {
    flash('ok', r.message)
    const no = r.order?.派工单编号
    await reloadAll()
    if (no) await selectOrder(no)
  } else {
    flash('err', r.message)
  }
}

async function claimOrder() {
  const r = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}/claim`, { 领取人: claimForm.person })
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) await reloadAll()
}

async function addSubmission() {
  const r = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}/submissions`, {
    交件人: subForm.person, 交件人角色: subForm.role, 底片类型: subForm.kind,
    拍摄角度: subForm.angle, 比例尺: subForm.scale, 比例核准: !!subForm.verified,
  })
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) await reloadAll()
}

async function verifyScale(s: any) {
  const r = await api(`/api/reshoot/submissions/${encodeURIComponent(s.交件号)}/verify-scale`, { 核准人: s.交件人 || '资料员U' })
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) await reloadAll()
}

async function closeSubmission(s: any) {
  const r = await api(`/api/reshoot/submissions/${encodeURIComponent(s.交件号)}/close`, { 操作人: s.交件人 })
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) await reloadAll()
}

async function deliver() {
  const body: Record<string, any> = {
    交片人: deliverForm.person,
    拍摄角度: deliverForm.angle,
    比例尺: deliverForm.scale,
    比例核准: !!deliverForm.verified,
  }
  if (deliverForm.subNo.trim()) body.交件号 = deliverForm.subNo.trim()
  if (order.value?.领取号) body.领取号 = order.value.领取号
  const r = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}/deliver`, body)
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) {
    deliverForm.subNo = ''
    await reloadAll()
  }
}

async function reopenClaim() {
  const no = claimLookup.value.trim()
  if (!no) return
  claimResult.value = await api(`/api/reshoot/claims/${encodeURIComponent(no)}`)
  if (claimResult.value?.ok === false) flash('err', claimResult.value.message)
}

async function closeOrder() {
  const r = await api(`/api/reshoot/orders/${encodeURIComponent(selectedNo.value)}/close`, { 操作人: order.value?.领取人 || '领取人' })
  flash(r.ok ? 'ok' : 'err', r.message)
  if (r.ok) await reloadAll()
}

function statusClass(status: string) {
  if (status === '已归档') return 'badge-ok'
  if (status === '已关闭') return 'badge-muted'
  if (status === '已领取') return 'badge-warn'
  return 'badge-info'
}

function formatSameCode(list: any[]): string {
  return (list || []).map((f) => `${f.遗迹编号}@${f.所属探方}`).join('、')
}

onMounted(() => {
  void reloadAll()
  void reopenClaim()
})
</script>

<style scoped>
.reshoot-console { max-width: 1500px; }
.console-message { padding: 10px 14px; border-radius: 8px; margin: 8px 0 14px; font-size: 13px; }
.msg-ok { background: #ecfdf3; border: 1px solid #a6f4c5; color: #027a48; }
.msg-err { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; }
.stat-value.warn { color: #d97706; }
.stat-value.ok { color: #16a34a; }
.console-grid { display: grid; grid-template-columns: minmax(380px, 1fr) minmax(560px, 1.5fr); gap: 14px; align-items: start; }
.console-col { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.panel { background: #fff; border: 1px solid var(--border, #e0e0e0); border-radius: 10px; padding: 14px 16px; }
.panel h3 { margin: 0 0 10px; font-size: 15px; }
.panel h4 { margin: 14px 0 8px; font-size: 13px; color: #344054; }
.panel-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.panel-actions { display: flex; gap: 8px; }
.mini-form { display: flex; flex-direction: column; gap: 8px; }
.mini-form label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #667085; }
.mini-form input, .mini-form select, .inline-form input, .claim-lookup input {
  border: 1px solid var(--border, #d0d5dd); border-radius: 6px; padding: 7px 9px; font-size: 13px; background: #fff;
}
.grid-form { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; align-items: end; }
.grid-form .check-label { flex-direction: row; align-items: center; gap: 6px; }
.grid-form .btn { grid-column: span 3; }
.inline-form { display: flex; gap: 8px; margin-bottom: 8px; }
.inline-form input { flex: 1; min-width: 0; }
.claim-lookup { margin-top: 0; }
.claim-result { margin-top: 8px; padding: 10px 12px; background: #f8fafc; border: 1px solid #e4e7ec; border-radius: 8px; font-size: 13px; }
.ok-line { color: #027a48; margin: 0 0 4px; }
.warn-line { color: #b42318; margin: 0 0 4px; }
.work-block { border-top: 1px dashed #e4e7ec; padding-top: 6px; margin-top: 6px; }
.kv-grid { display: grid; grid-template-columns: 92px 1fr; gap: 4px 12px; margin: 8px 0; font-size: 13px; }
.kv-grid dt { color: #98a2b3; }
.kv-grid dd { margin: 0; }
.kv-grid.compact { grid-template-columns: 96px 1fr; }
.small { font-size: 11px; }
.muted { color: #98a2b3; }
.code-cell { font-weight: 600; white-space: nowrap; }
tr.selected { background: #eff6ff; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; white-space: nowrap; }
.badge-info { background: #e0efff; color: #175cd3; }
.badge-warn { background: #fffaeb; color: #b54708; border: 1px solid #fedf89; }
.badge-ok { background: #ecfdf3; color: #027a48; }
.badge-muted { background: #f2f4f7; color: #475467; }
.tag-missing { color: #b42318; font-weight: 600; font-size: 12px; }
.tag-filled { color: #027a48; font-weight: 600; font-size: 12px; }
.ok-text { color: #027a48; font-size: 12px; }
.warn-text { color: #b54708; font-size: 12px; }
.event-log { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.event-log li { padding: 6px 8px; background: #f9fafb; border-radius: 6px; }
.conclusion { background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; }
.result-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 12px 0; }
.result-card, .party-card { border: 1px solid #e4e7ec; border-radius: 8px; padding: 10px 12px; background: #fcfcfd; }
.result-card h5, .party-head { margin: 0 0 6px; font-size: 13px; }
.party-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 10px; }
.party-items { margin: 0; padding-left: 16px; font-size: 12px; display: flex; flex-direction: column; gap: 3px; }
.close-path { font-size: 12px; color: #344054; background: #f8fafc; border-radius: 6px; padding: 6px 8px; margin: 8px 0 4px; }
.receipt-list { margin: 6px 0 0; padding-left: 16px; font-size: 11px; color: #475467; display: flex; flex-direction: column; gap: 2px; }
@media (max-width: 1100px) { .console-grid { grid-template-columns: 1fr; } .grid-form { grid-template-columns: repeat(2, 1fr); } .grid-form .btn { grid-column: span 2; } .result-grid { grid-template-columns: 1fr; } }
</style>
