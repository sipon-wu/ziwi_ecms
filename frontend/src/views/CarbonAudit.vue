<template>
  <div class="page">
    <h2 class="page-title">碳核查支撑 · 审核工作台</h2>

    <div v-if="loading" class="loading">加载中...</div>

    <template v-if="!loading && data">
      <!-- 概览 KPI -->
      <div class="kpi-row">
        <div class="kpi-card">
          <div class="kpi-label">核查年度</div>
          <div class="kpi-val">{{ data.year || new Date().getFullYear() }}</div>
        </div>
        <div class="kpi-card" :class="statusCardClass(data.audit_status)">
          <div class="kpi-label">整体状态</div>
          <div class="kpi-val kpi-status">{{ statusText(data.audit_status) }}</div>
        </div>
      </div>

      <!-- 四阶段概览 -->
      <div class="section">
        <h3>审核进度</h3>
        <div class="stage-grid">
          <div class="stage-card" v-for="k in stageKeys" :key="k">
            <div class="stage-name">{{ stageLabels[k] }}</div>
            <div class="stage-badge" :class="stageBadgeClass(stages[k] && stages[k].status)">
              {{ statusText(stages[k] && stages[k].status) }}
            </div>
            <div class="stage-meta" v-if="stages[k] && stages[k].by">
              {{ stages[k].by }} · {{ stages[k].at }}
            </div>
            <div class="stage-meta" v-else>尚未提交</div>
          </div>
        </div>
      </div>

      <!-- 标签页 -->
      <div class="tabs">
        <button v-for="t in tabs" :key="t.key" :class="['tab', activeTab === t.key ? 'active' : '']"
                @click="activeTab = t.key">{{ t.label }}</button>
      </div>

      <!-- 数据质量 -->
      <div class="section" v-if="activeTab === 'data_quality'">
        <h3>数据质量审核</h3>
        <p class="hint">对能耗/排放数据的缺失、异常与超阈值报警逐条确认闭环；确认无误后提交本环节结论。</p>
        <table v-if="alarms.length" class="data-table">
          <thead>
            <tr><th>设备</th><th>仪表</th><th>等级</th><th>报警信息</th><th>状态</th><th>处理意见</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="a in alarms" :key="a.id">
              <td>{{ a.device_group }}</td>
              <td>{{ a.meter_name }}</td>
              <td>
                <span class="lv" :class="a.alarm_level === 'error' ? 'lv-danger' : 'lv-warn'">
                  {{ a.alarm_level === 'error' ? '严重' : '警告' }}
                </span>
              </td>
              <td>{{ a.alarm_msg }}</td>
              <td>
                <span class="st" :class="a.status === 'active' ? 'st-active' : 'st-done'">
                  {{ a.status === 'active' ? '未处理' : '已处理' }}
                </span>
              </td>
              <td class="opinion-cell">{{ a.handle_result || '-' }}</td>
              <td>
                <button v-if="canAudit && a.status !== 'resolved'" class="btn btn-sm" @click="confirmAlarm(a)">确认闭环</button>
                <span v-else class="muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty">暂无报警数据</div>
        <stage-bar :k="'data_quality'" />
      </div>

      <!-- 方法学 -->
      <div class="section" v-if="activeTab === 'methodology'">
        <h3>核算方法学审核</h3>
        <p class="hint">确认组织边界、排放源识别、因子引用与计算口径符合 GB/T 32150。</p>
        <div class="checklist">
          <div class="checklist-item" v-for="(item, i) in editItems" :key="i" :class="{ completed: item.done }">
            <input v-if="canAudit" type="checkbox" v-model="item.done" class="chk" />
            <div class="check-icon" :class="{ checked: item.done }">
              <span v-if="item.done">&#10003;</span><span v-else>{{ i + 1 }}</span>
            </div>
            <div class="check-content">
              <div class="check-name">{{ item.name }}</div>
              <div class="check-desc" v-if="item.description">{{ item.description }}</div>
            </div>
          </div>
        </div>
        <stage-bar :k="'methodology'" />
      </div>

      <!-- 报告签发 -->
      <div class="section" v-if="activeTab === 'report'">
        <h3>排放报告审核与签发</h3>
        <p class="hint">核对核算结果后，内部通过签发或退回（退回须填原因）。</p>
        <div class="report-preview" v-if="accounting">
          <div class="rp-item"><span>核算周期</span><b>{{ accounting.month }}</b></div>
          <div class="rp-item"><span>月度排放量</span><b>{{ accounting.used_ton }} tCO₂</b></div>
          <div class="rp-item"><span>排放预算</span><b>{{ accounting.allocated_ton }} tCO₂</b></div>
          <div class="rp-item"><span>剩余额度</span><b>{{ accounting.remaining_ton }} tCO₂</b></div>
          <div class="rp-item"><span>预算占用</span><b :class="accounting.warning ? 'warn' : ''">{{ accounting.percent }}%</b></div>
        </div>
        <stage-bar :k="'report'" :allowFail="true" />
      </div>

      <!-- 材料提交 -->
      <div class="section" v-if="activeTab === 'material'">
        <h3>核查材料组织与提交</h3>
        <p class="hint">勾选需提交的核查证据包，填写核查机构与提交日期后打包提交。</p>
        <div class="mat-list">
          <label class="mat-item" v-for="(f, i) in data.audit_files" :key="i">
            <input type="checkbox" :value="f.name" v-model="matChecked" />
            <span>{{ f.name }}</span><span class="mat-meta">{{ f.format }} · {{ f.size }}</span>
          </label>
        </div>
        <div class="op-row" v-if="canAudit">
          <span class="op-label">核查机构</span>
          <input v-model="stageForm.material.submit_org" class="op-input" placeholder="如：中环联合认证中心" />
        </div>
        <div class="op-row" v-if="canAudit">
          <span class="op-label">提交日期</span>
          <input v-model="stageForm.material.submit_date" class="op-input" type="date" />
        </div>
        <stage-bar :k="'material'" />
      </div>

      <div class="readonly-tip" v-if="!canAudit">
        当前账号为只读角色，仅供查看审核进度；如需提交审核结论，请使用审核员账号登录。
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, h } from 'vue'
import { useEnergyStore } from '../store/energy'
import { hasPerm } from '../auth-permissions'

const store = useEnergyStore()
const loading = ref(true)
const data = ref(null)
const stages = ref({})
const editItems = ref([])
const alarms = ref([])
const accounting = ref(null)
const activeTab = ref('overview')
const matChecked = ref([])
const submitting = ref(false)

const user = JSON.parse(localStorage.getItem('user') || '{}')
const canAudit = hasPerm(user.role, 'audit')

const stageKeys = ['data_quality', 'methodology', 'report', 'material']
const stageLabels = { data_quality: '数据质量', methodology: '核算方法学', report: '报告签发', material: '材料提交' }
const tabs = [
  { key: 'overview', label: '概览' },
  { key: 'data_quality', label: '数据质量' },
  { key: 'methodology', label: '方法学' },
  { key: 'report', label: '报告签发' },
  { key: 'material', label: '材料提交' },
]

const stageForm = reactive({
  data_quality: { status: 'pending', opinion: '' },
  methodology: { status: 'pending', opinion: '' },
  report: { status: 'pending', opinion: '' },
  material: { status: 'pending', opinion: '', submit_org: '', submit_date: '' },
})

function statusText(s) {
  return { pending: '待核查', in_progress: '核查中', completed: '已通过', failed: '未通过' }[s] || s || '-'
}
function statusCardClass(s) {
  if (s === 'completed') return 'card-green'
  if (s === 'in_progress') return 'card-blue'
  if (s === 'failed') return 'card-red'
  return ''
}
function stageBadgeClass(s) {
  if (s === 'completed') return 'badge-green'
  if (s === 'in_progress') return 'badge-blue'
  if (s === 'failed') return 'badge-red'
  return 'badge-gray'
}

async function load() {
  loading.value = true
  const yr = new Date().getFullYear()
  try {
    data.value = await store.fetchJSONRaw(`/api/carbon/audit?year=${yr}`)
    stages.value = data.value.stages || {}
    editItems.value = (data.value.items || []).map(x => ({ ...x }))
    for (const k of stageKeys) {
      const s = stages.value[k] || {}
      stageForm[k].status = s.status || 'pending'
      stageForm[k].opinion = s.opinion || ''
      stageForm[k].submit_org = s.submit_org || ''
      stageForm[k].submit_date = s.submit_date || ''
    }
    const al = await store.fetchJSONRaw('/api/monitoring/alarms?status=all')
    alarms.value = (al && al.items) || []
    try { accounting.value = await store.fetchJSONRaw('/api/carbon/accounting') } catch (e) { accounting.value = null }
  } catch (e) {
    console.error(e)
  } finally {
    loading.value = false
  }
}

async function submitStage(k) {
  if (!canAudit) return
  submitting.value = true
  try {
    const f = stageForm[k]
    const payload = {
      year: data.value.year, stage: k, status: f.status, opinion: f.opinion,
      audited_by: user.username || user.role || 'auditor',
    }
    if (k === 'material') { payload.submit_org = f.submit_org; payload.submit_date = f.submit_date }
    if (k === 'methodology') payload.items = editItems.value
    const res = await store.postJSONRaw('/api/carbon/audit', payload)
    if (res && res.error) alert('提交失败：' + res.error)
    else { alert('已保存：' + stageLabels[k]); await load() }
  } catch (e) {
    console.error(e); alert('提交失败，请重试')
  } finally {
    submitting.value = false
  }
}

async function confirmAlarm(a) {
  if (!canAudit) return
  try {
    const res = await store.postJSONRaw(`/api/monitoring/alarms/${a.id}/handle`, {
      status: 'resolved',
      handle_result: '数据质量复核确认闭环',
      handled_by: user.username || user.role || 'auditor',
    })
    if (res && res.error) alert('操作失败：' + res.error)
    else { alert('报警已确认闭环'); await load() }
  } catch (e) {
    console.error(e); alert('操作失败，请重试')
  }
}

// 内联「环节提交条」组件
const stageBar = {
  props: { k: String, allowFail: { type: Boolean, default: false } },
  setup(props) {
    const opts = [
      { value: 'pending', label: '待核查' },
      { value: 'in_progress', label: '核查中' },
      { value: 'completed', label: '通过' },
    ]
    if (props.allowFail) opts.push({ value: 'failed', label: '退回' })
    return () => canAudit ? h('div', { class: 'stage-bar' }, [
      h('div', { class: 'op-row' }, [
        h('span', { class: 'op-label' }, '本环节结论'),
        h('div', { class: 'seg' }, opts.map(o =>
          h('button', {
            class: ['seg-btn', stageForm[props.k].status === o.value ? 'active' : ''],
            onClick: () => { stageForm[props.k].status = o.value }
          }, o.label))),
      ]),
      h('div', { class: 'op-row' }, [
        h('span', { class: 'op-label' }, '审核意见'),
        h('textarea', {
          class: 'op-text', rows: 2, placeholder: '填写审核意见...',
          value: stageForm[props.k].opinion,
          onInput: (e) => { stageForm[props.k].opinion = e.target.value }
        }),
      ]),
      h('div', { class: 'op-actions' }, [
        h('button', {
          class: 'btn btn-primary', disabled: submitting.value,
          onClick: () => submitStage(props.k)
        }, submitting.value ? '提交中...' : '提交本环节'),
      ]),
    ]) : h('div', { class: 'readonly-tip' }, '只读角色不可提交')
  }
}

onMounted(() => { load() })
</script>

<style scoped>
.page { display:flex; flex-direction:column; gap:16px }
.page-title { font-size:18px; font-weight:700; color:#1a1a1a; margin:0 }
.section { background:#fff; border:1px solid #e8eaed; border-radius:10px; padding:20px }
.section h3 { font-size:15px; color:#333; margin:0 0 8px 0 }
.loading { text-align:center; padding:60px; color:#aaa; font-size:14px }
.hint { font-size:12px; color:#999; margin:0 0 14px 0 }

.kpi-row { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px }
.kpi-card { background:#fff; border:1px solid #e8eaed; border-radius:10px; padding:18px; position:relative }
.kpi-card::before { content:''; position:absolute; left:0; top:0; width:3px; height:100%; background:#0d7377; border-radius:3px 0 0 3px }
.kpi-card.card-green::before { background:#14b8a6 }
.kpi-card.card-blue::before { background:#4da6ff }
.kpi-card.card-red::before { background:#dc2626 }
.kpi-label { font-size:12px; color:#999; margin-bottom:6px }
.kpi-val { font-size:22px; font-weight:700; color:#333 }
.kpi-val.kpi-status { color:#0d7377 }

.stage-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px }
.stage-card { background:#f8fafc; border:1px solid #e8eaed; border-radius:8px; padding:14px }
.stage-name { font-size:13px; color:#333; font-weight:600; margin-bottom:8px }
.stage-badge { display:inline-block; padding:3px 10px; border-radius:10px; font-size:12px; font-weight:600 }
.stage-meta { font-size:11px; color:#999; margin-top:8px }
.badge-green { background:#e6f7ec; color:#00a854 }
.badge-blue { background:#e8f3ff; color:#4da6ff }
.badge-red { background:#fff1f0; color:#e74c3c }
.badge-gray { background:#f5f5f5; color:#999 }

.tabs { display:flex; gap:4px; border-bottom:1px solid #e8eaed }
.tab { padding:10px 18px; border:none; background:none; cursor:pointer; font-size:14px; color:#666; border-bottom:2px solid transparent }
.tab.active { color:#0d7377; border-bottom-color:#0d7377; font-weight:600 }

.data-table { width:100%; border-collapse:collapse; font-size:13px }
.data-table th, .data-table td { text-align:left; padding:10px 8px; border-bottom:1px solid #f5f5f5 }
.data-table th { color:#999; font-weight:600; background:#fafafa }
.lv { padding:2px 8px; border-radius:8px; font-size:12px; font-weight:600 }
.lv-danger { background:#fff1f0; color:#e74c3c }
.lv-warn { background:#fff7e6; color:#fa8c16 }
.st { padding:2px 8px; border-radius:8px; font-size:12px; font-weight:600 }
.st-active { background:#fff1f0; color:#e74c3c }
.st-done { background:#e6f7ec; color:#00a854 }
.opinion-cell { color:#666; max-width:200px }
.muted { color:#ccc }
.empty { text-align:center; padding:30px; color:#aaa }

.checklist { display:flex; flex-direction:column; gap:4px }
.checklist-item { display:flex; align-items:flex-start; gap:14px; padding:12px 0; border-bottom:1px solid #f5f5f5 }
.checklist-item.completed { opacity:0.7 }
.chk { width:18px; height:18px; margin-top:3px; cursor:pointer; flex-shrink:0 }
.check-icon { width:26px; height:26px; border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:13px; font-weight:700; flex-shrink:0; border:2px solid #d9d9d9; color:#999; background:#fff }
.check-icon.checked { background:#0d7377; border-color:#0d7377; color:#fff }
.check-content { flex:1; min-width:0 }
.check-name { font-size:14px; color:#333; font-weight:500 }
.check-desc { font-size:12px; color:#999; margin-top:2px }

.report-preview { background:#f8fafc; border:1px solid #e8eaed; border-radius:8px; padding:14px; margin-bottom:6px }
.rp-item { display:flex; justify-content:space-between; padding:8px 0; border-bottom:1px solid #eee; font-size:13px }
.rp-item:last-child { border-bottom:none }
.rp-item span { color:#999 }
.rp-item b { color:#333 }
.rp-item b.warn { color:#e74c3c }

.mat-list { display:flex; flex-direction:column; gap:6px; margin-bottom:6px }
.mat-item { display:flex; align-items:center; gap:10px; padding:10px; background:#f8fafc; border:1px solid #e8eaed; border-radius:6px; cursor:pointer; font-size:13px }
.mat-meta { color:#999; margin-left:auto }

.op-row { display:flex; gap:14px; align-items:flex-start; margin-top:12px }
.op-label { width:72px; flex-shrink:0; font-size:13px; color:#666; padding-top:6px }
.seg { display:flex; gap:8px; flex-wrap:wrap }
.seg-btn { padding:6px 16px; border:1px solid #d9d9d9; background:#fff; border-radius:6px; cursor:pointer; font-size:13px; color:#555 }
.seg-btn.active { background:#0d7377; border-color:#0d7377; color:#fff }
.op-text { flex:1; min-width:0; border:1px solid #e0e0e0; border-radius:6px; padding:8px 10px; font-size:13px; resize:vertical; font-family:inherit }
.op-input { flex:1; min-width:0; border:1px solid #e0e0e0; border-radius:6px; padding:8px 10px; font-size:13px }
.op-actions { margin-top:12px }
.stage-bar { border-top:1px dashed #eee; margin-top:16px; padding-top:12px }
.readonly-tip { font-size:13px; color:#999; background:#f8fafc; border:1px dashed #e0e0e0; border-radius:8px; padding:14px; text-align:center }

.btn { padding:6px 18px; border:none; border-radius:6px; cursor:pointer; font-size:13px; white-space:nowrap }
.btn-primary { background:#0d7377; color:#fff }
.btn-primary:hover { opacity:0.85 }
.btn-primary:disabled { opacity:0.6; cursor:not-allowed }
.btn-sm { padding:4px 12px; background:#0d7377; color:#fff; font-size:12px }
</style>
