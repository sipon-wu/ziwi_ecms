<template>
  <div class="page">
    <h2 class="page-title">报警管理</h2>

    <!-- Tabs -->
    <div class="tabs">
      <button :class="['tab-btn', { active: activeTab === 'active' }]" @click="switchTab('active')">实时报警</button>
      <button :class="['tab-btn', { active: activeTab === 'history' }]" @click="switchTab('history')">历史报警</button>
      <button :class="['tab-btn', { active: activeTab === 'rules' }]" @click="switchTab('rules')">报警规则</button>
    </div>

    <div v-if="loading" class="loading">加载中...</div>

    <!-- 设备筛选（穿透到具体设备） -->
    <div class="filter-bar" v-if="activeTab !== 'rules' && !loading">
      <label>按设备筛选：</label>
      <select v-model="filterDevice" @change="switchTab(activeTab)">
        <option value="">全部设备</option>
        <option v-for="d in deviceOptions" :key="d" :value="d">{{ d }}</option>
      </select>
      <span class="filter-hint" v-if="filterDevice">当前筛选：{{ filterDevice }}</span>
    </div>

    <!-- 实时/历史报警表格 -->
    <div class="section" v-if="activeTab !== 'rules' && !loading">
      <table v-if="alarms.length">
        <thead>
          <tr>
            <th>时间</th>
            <th>设备</th>
            <th>仪表</th>
            <th>报警等级</th>
            <th>报警信息</th>
            <th>状态</th>
            <th v-if="activeTab === 'history'">处理意见</th>
            <th v-if="activeTab === 'history'">处理人</th>
            <th v-if="activeTab === 'history'">处理时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in alarms" :key="a.id">
            <td>{{ a.created_at }}</td>
            <td>{{ a.device_group }}</td>
            <td>{{ a.meter_name }}</td>
            <td>
              <span class="level-badge" :class="a.alarm_level === 'error' ? 'level-danger' : 'level-warning'">
                {{ a.alarm_level === 'error' ? '严重' : a.alarm_level === 'info' ? '提示' : '警告' }}
              </span>
            </td>
            <td>{{ a.alarm_msg }}</td>
            <td>
              <span class="status-badge" :class="statusClass(a.status)">
                {{ a.status === 'active' ? '未处理' : a.status === 'pending' ? '待确认' : '已处理' }}
              </span>
            </td>
            <td v-if="activeTab === 'history'" class="handle-cell">{{ a.handle_result || '—' }}</td>
            <td v-if="activeTab === 'history'">{{ a.handled_by || '—' }}</td>
            <td v-if="activeTab === 'history'">{{ a.handled_at || '—' }}</td>
            <td>
              <button class="btn btn-sm btn-primary" @click="openHandle(a)">处理</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty">暂无报警数据</div>
    </div>

    <!-- 报警规则 Tab -->
    <div class="section" v-if="activeTab === 'rules' && !loading">
      <div class="section-header">
        <h3>报警规则</h3>
        <div class="header-btns">
          <button class="btn btn-outline" @click="runRules" :disabled="running">
            {{ running ? '检测中...' : '立即执行检测' }}
          </button>
          <button class="btn btn-primary" @click="openAddRule">添加规则</button>
        </div>
      </div>
      <div v-if="evalMsg" class="eval-box" :class="{ warn: evalUnmatched.length }">
        {{ evalMsg }}
        <div v-if="evalUnmatched.length" class="eval-warn">
          失效规则（目标在能耗数据中不存在，永不会触发）：
          <span v-for="u in evalUnmatched" :key="u.id">#{{ u.id }} {{ u.target }}（{{ u.reason }}）&nbsp;</span>
        </div>
      </div>
      <table v-if="rules.length">
        <thead>
          <tr>
            <th>规则名称</th>
            <th>监测目标（部门/设备）</th>
            <th>指标</th>
            <th>条件</th>
            <th>阈值</th>
            <th>等级</th>
            <th>状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in rules" :key="r.id">
            <td>{{ r.message }}</td>
            <td>{{ r.device_group }}</td>
            <td>{{ r.metric }}</td>
            <td>{{ opLabel(r.operator) }}</td>
            <td>{{ r.threshold }}</td>
            <td>
              <span class="level-badge" :class="r.level === 'error' ? 'level-danger' : 'level-warning'">
                {{ r.level === 'error' ? '严重' : r.level === 'info' ? '提示' : '警告' }}
              </span>
            </td>
            <td>
              <span class="status-badge" :class="r.enabled ? 'status-active' : 'status-resolved'">
                {{ r.enabled ? '启用' : '停用' }}
              </span>
            </td>
            <td><button class="btn btn-sm btn-danger" @click="deleteRule(r)">删除</button></td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty">暂无报警规则</div>
    </div>

    <!-- 添加规则弹窗 -->
    <div class="modal-overlay" v-if="showAddRule" @click.self="showAddRule = false">
      <div class="modal">
        <h3>添加报警规则</h3>
        <form @submit.prevent="submitRule">
          <div class="form-group">
            <label>规则名称（将作为报警信息）</label>
            <input v-model="newRule.message" type="text" required placeholder="如：功率接近满载" />
          </div>
          <div class="form-group">
            <label>监测目标</label>
            <select v-model="newRule.device_group" required>
              <option value="">-- 请选择 --</option>
              <optgroup label="按部门（部门内所有设备合计）">
                <option v-for="d in ruleOptions.departments" :key="'dept-' + d" :value="d">{{ d }}</option>
              </optgroup>
              <optgroup label="按设备（逐台判断）">
                <option v-for="d in ruleOptions.devices" :key="'dev-' + d" :value="d">{{ d }}</option>
              </optgroup>
            </select>
            <p class="form-hint">仅列出能耗数据中真实存在的目标，保证规则能被触发</p>
          </div>
          <div class="form-group">
            <label>指标</label>
            <select v-model="newRule.metric" required>
              <option v-for="m in ruleOptions.metrics" :key="m" :value="m">{{ m }}</option>
            </select>
          </div>
          <div class="form-group">
            <label>条件</label>
            <select v-model="newRule.operator">
              <option v-for="o in ruleOptions.operators" :key="o.value" :value="o.value">
                {{ opLabel(o.value) }}（{{ o.label }}）
              </option>
            </select>
          </div>
          <div class="form-group">
            <label>阈值</label>
            <input v-model.number="newRule.threshold" type="number" step="0.01" required />
          </div>
          <div class="form-group">
            <label>报警等级</label>
            <select v-model="newRule.level">
              <option value="warning">警告</option>
              <option value="error">严重</option>
              <option value="info">提示</option>
            </select>
          </div>
          <p v-if="ruleErr" class="form-err">{{ ruleErr }}</p>
          <div class="modal-btns">
            <button type="button" class="btn btn-cancel" @click="showAddRule = false">取消</button>
            <button type="submit" class="btn btn-primary" :disabled="submitting">
              {{ submitting ? '提交中...' : '确认添加' }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- 处理报警弹窗 -->
    <div class="modal-overlay" v-if="showHandle" @click.self="showHandle = false">
      <div class="modal">
        <h3>处理报警</h3>
        <div class="form-group">
          <label>报警信息</label>
          <div class="readonly-box">{{ handleForm.alarm_msg }}</div>
        </div>
        <div class="form-group">
          <label>处理状态</label>
          <select v-model="handleForm.status">
            <option value="pending">待确认（处理中）</option>
            <option value="resolved">已处理</option>
            <option value="active">重新打开</option>
          </select>
        </div>
        <div class="form-group">
          <label>处理意见</label>
          <textarea v-model="handleForm.result" rows="3" placeholder="请填写处理说明 / 结果"></textarea>
        </div>
        <div class="form-group">
          <label>处理人</label>
          <input :value="currentUser" disabled />
        </div>
        <div class="modal-btns">
          <button type="button" class="btn btn-cancel" @click="showHandle = false">取消</button>
          <button type="button" class="btn btn-primary" @click="submitHandle">保存</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useEnergyStore } from '../store/energy'

const store = useEnergyStore()
const loading = ref(true)
const activeTab = ref('active')
const alarms = ref([])
const rules = ref([])
const showAddRule = ref(false)
const deviceOptions = ref([])
const filterDevice = ref('')
const submitting = ref(false)
const running = ref(false)
const ruleErr = ref('')
const evalMsg = ref('')
const evalUnmatched = ref([])
const OP_LABEL = { gt: '大于', lt: '小于', gte: '大于等于', lte: '小于等于', eq: '等于' }
const ruleOptions = ref({ departments: [], devices: [], metrics: ['功率', '电流', '电压', '功率因数'], operators: [] })
const newRule = ref({
  message: '',
  device_group: '',
  metric: '功率',
  operator: 'gt',
  threshold: 0,
  level: 'warning'
})

function opLabel(v) {
  return OP_LABEL[v] || v
}

const currentUser = ref('操作员')
try {
  currentUser.value = JSON.parse(localStorage.getItem('user') || '{}').username || '操作员'
} catch (e) { /* ignore */ }
const showHandle = ref(false)
const handleForm = ref({ id: null, alarm_msg: '', status: 'resolved', result: '' })

function statusClass(s) {
  return s === 'active' ? 'status-active' : s === 'pending' ? 'status-pending' : 'status-resolved'
}

function openHandle(a) {
  handleForm.value = {
    id: a.id,
    alarm_msg: a.alarm_msg,
    status: a.status === 'active' ? 'pending' : (a.status || 'resolved'),
    result: a.handle_result || ''
  }
  showHandle.value = true
}

async function submitHandle() {
  const resp = await store.postJSONRaw(`/api/monitoring/alarms/${handleForm.value.id}/handle`, {
    status: handleForm.value.status,
    handle_result: handleForm.value.result,
    handled_by: currentUser.value
  })
  showHandle.value = false
  if (resp && resp.code === 0) {
    switchTab(activeTab.value)
  } else {
    alert(resp?.message || '处理保存失败')
  }
}

async function switchTab(tab) {
  activeTab.value = tab
  loading.value = true
  try {
    if (tab === 'active') {
      const qs = filterDevice.value ? '&meter_name=' + encodeURIComponent(filterDevice.value) : ''
      const resp = await store.fetchJSONRaw('/api/monitoring/alarms?status=active' + qs)
      alarms.value = resp?.items || resp || []
    } else if (tab === 'history') {
      const qs = filterDevice.value ? '&meter_name=' + encodeURIComponent(filterDevice.value) : ''
      const resp = await store.fetchJSONRaw('/api/monitoring/alarms?status=all' + qs)
      alarms.value = resp?.items || resp || []
    } else if (tab === 'rules') {
      const resp = await store.fetchJSONRaw('/api/monitoring/alarm_rules')
      rules.value = resp?.items || resp?.rules || resp || []
    }
  } finally {
    loading.value = false
  }
}

async function openAddRule() {
  ruleErr.value = ''
  await loadRuleOptions()
  showAddRule.value = true
}

async function loadRuleOptions() {
  try {
    const r = await store.fetchJSONRaw('/api/monitoring/alarm_rules/options')
    if (r) ruleOptions.value = r
  } catch (e) { /* ignore */ }
}

// 真实落库（原实现只往本地数组 unshift，刷新即丢失）
async function submitRule() {
  ruleErr.value = ''
  submitting.value = true
  try {
    const resp = await store.postJSONRaw('/api/monitoring/alarm_rules', {
      device_group: newRule.value.device_group,
      metric: newRule.value.metric,
      operator: newRule.value.operator,
      threshold: newRule.value.threshold,
      level: newRule.value.level,
      message: newRule.value.message
    })
    if (resp && resp.code === 0) {
      showAddRule.value = false
      newRule.value = { message: '', device_group: '', metric: '功率', operator: 'gt', threshold: 0, level: 'warning' }
      await switchTab('rules')
    } else {
      ruleErr.value = resp?.message || resp?.detail || '添加失败'
    }
  } catch (e) {
    ruleErr.value = '添加失败：' + e.message
  } finally {
    submitting.value = false
  }
}

async function deleteRule(r) {
  if (!confirm(`确认删除规则「${r.message}」？`)) return
  const resp = await store.requestRaw(`/api/monitoring/alarm_rules/${r.id}`, 'DELETE')
  if (resp && resp.code === 0) {
    await switchTab('rules')
  } else {
    alert(resp?.message || resp?.detail || '删除失败')
  }
}

// 手动触发规则引擎，把规则真正转化为报警（闭环验证入口）
async function runRules() {
  running.value = true
  evalMsg.value = ''
  evalUnmatched.value = []
  try {
    const resp = await store.postJSONRaw('/api/monitoring/alarm_rules/evaluate', {})
    if (resp && resp.code === 0) {
      const d = resp.data || {}
      evalUnmatched.value = d.unmatched_rules || []
      evalMsg.value = `检测数据时点 ${d.timestamp || '-'}：评估 ${d.evaluated} 条规则，`
        + `命中对象 ${d.matched} 个，新增报警 ${d.created} 条`
        + (d.created === 0 ? '（未越限或同类报警已存在）' : '')
    } else {
      evalMsg.value = resp?.message || resp?.detail || '检测失败'
    }
  } catch (e) {
    evalMsg.value = '检测失败：' + e.message
  } finally {
    running.value = false
  }
}

async function loadDeviceOptions() {
  try {
    const r = await store.fetchJSONRaw('/api/device/list')
    deviceOptions.value = (r?.devices || []).map(d => d.device_name).filter(Boolean)
  } catch (e) { /* ignore */ }
}
onMounted(() => { loadDeviceOptions(); switchTab('active') })
</script>

<style scoped>
.page { display:flex; flex-direction:column; gap:16px }
.page-title { font-size:20px; color:#333; margin:0 }
.loading { text-align:center; padding:60px; color:#aaa; font-size:14px }

.tabs { display:flex; gap:8px }
.tab-btn { padding:8px 20px; border:1px solid #d9d9d9; border-radius:6px; background:#fff; color:#666; cursor:pointer; font-size:13px; transition:all 0.2s }
.tab-btn.active { background:#0d7377; color:#fff; border-color:#0d7377 }
.tab-btn:hover:not(.active) { border-color:#0d7377; color:#0d7377 }

.section { background:#fff; border:1px solid #e8eaed; border-radius:10px; padding:20px; overflow-x:auto }
.section-header { display:flex; justify-content:space-between; align-items:center; margin-bottom:12px }
.section-header h3 { font-size:15px; color:#333; margin:0 }

table { width:100%; border-collapse:collapse; font-size:13px }
th, td { padding:10px 12px; text-align:left; border-bottom:1px solid #f0f0f0 }
th { background:#fafafa; color:#666; font-weight:600; white-space:nowrap }
td { color:#333 }

.level-badge { display:inline-block; padding:3px 10px; border-radius:10px; font-size:12px; font-weight:600 }
.level-danger { background:#fff1f0; color:#e74c3c }
.level-warning { background:#fff7e6; color:#f39c12 }

.status-badge { display:inline-block; padding:3px 10px; border-radius:10px; font-size:12px; font-weight:600 }
.status-active { background:#fff1f0; color:#e74c3c }
.status-resolved { background:#e6f7ec; color:#00a854 }
.status-pending { background:#fff7e6; color:#f39c12 }

.btn-sm { padding:5px 12px; font-size:12px }
.btn-danger { background:#fff1f0; color:#e74c3c; border:1px solid #ffccc7 }
.btn-outline { background:#fff; color:#0d7377; border:1px solid #0d7377 }
.btn:disabled { opacity:0.5; cursor:not-allowed }
.header-btns { display:flex; gap:10px }
.eval-box { background:#f0faf7; border:1px solid #b7e4d8; color:#0d7377; border-radius:8px; padding:10px 14px; font-size:12px; margin-bottom:12px }
.eval-box.warn { background:#fffbe6; border-color:#ffe58f; color:#ad6800 }
.eval-warn { margin-top:6px; font-size:11px; line-height:1.7 }
.form-hint { font-size:11px; color:#999; margin:4px 0 0 }
.form-err { font-size:12px; color:#e74c3c; margin:8px 0 0 }
.readonly-box { padding:8px 12px; background:#f7f8fa; border:1px solid #e8eaed; border-radius:6px; font-size:13px; color:#333 }
.handle-cell { max-width:260px; white-space:pre-wrap; word-break:break-word; color:#555 }

.empty { text-align:center; padding:40px; color:#aaa; font-size:13px }

.btn { padding:8px 18px; border:none; border-radius:6px; cursor:pointer; font-size:13px }
.btn-primary { background:#0d7377; color:#fff }
.btn-primary:hover { opacity:0.85 }
.btn-cancel { background:#f0f0f0; color:#666 }

.modal-overlay { position:fixed; top:0; left:0; width:100%; height:100%; background:rgba(0,0,0,0.4); display:flex; align-items:center; justify-content:center; z-index:1000 }
.modal { background:#fff; border-radius:12px; padding:24px; width:460px; max-height:80vh; overflow-y:auto }
.modal h3 { font-size:17px; margin:0 0 18px; color:#333 }

.form-group { margin-bottom:14px }
.form-group label { display:block; font-size:13px; color:#666; margin-bottom:4px }
.form-group input, .form-group select { width:100%; padding:8px 12px; border:1px solid #d9d9d9; border-radius:6px; font-size:13px; box-sizing:border-box }
.form-group input:focus, .form-group select:focus { outline:none; border-color:#0d7377 }

.modal-btns { display:flex; gap:10px; justify-content:flex-end; margin-top:20px }
</style>
