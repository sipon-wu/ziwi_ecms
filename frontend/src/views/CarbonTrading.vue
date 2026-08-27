<template>
<div class="page">
  <h2 class="title">碳交易管理</h2>
  <div v-if="data" class="kpi-row">
    <div class="kpi-card"><div class="kl">最新碳价</div><div class="kv">{{ data.current_price }} <small>元/吨</small></div><div class="kd">{{ data.price_date }}</div></div>
    <div class="kpi-card"><div class="kl">日涨跌</div><div class="kv" :class="data.change >= 0 ? 'up' : 'down'">{{ data.change >= 0 ? '+' : '' }}{{ data.change }}</div><div class="kd">元/吨</div></div>
    <div class="kpi-card"><div class="kl">当日成交量</div><div class="kv">{{ data.volume_today?.toLocaleString() }} <small>吨</small></div><div class="kd">来源：{{ data.data_source }}</div></div>
  </div>

  <div v-if="data" class="section">
    <h3>碳价走势（近 {{ data.trend?.length || 0 }} 个交易日）</h3>
    <div ref="chart" style="height:320px"></div>
  </div>

  <div v-if="data" class="section">
    <h3>配额交易</h3>
    <div class="trade-row">
      <select v-model="direction" class="sel"><option>买入</option><option>卖出</option></select>
      <input type="number" v-model.number="qty" placeholder="数量(吨)" class="inp" min="1" step="1" />
      <span class="hint">按最新碳价 {{ data.current_price }} 元/吨成交，预计金额 {{ estimate }} 元</span>
      <button class="btn btn-primary" @click="trade" :disabled="submitting">{{ submitting ? '提交中...' : '提交交易' }}</button>
    </div>
    <p v-if="msg" class="msg" :class="{ err: !ok }">{{ msg }}</p>
  </div>

  <div v-if="data" class="section">
    <h3>交易记录</h3>
    <table v-if="data.trades?.length">
      <thead><tr><th>时间</th><th>方向</th><th>数量(吨)</th><th>成交价(元/吨)</th><th>金额(元)</th><th>操作人</th></tr></thead>
      <tbody>
        <tr v-for="t in data.trades" :key="t.id">
          <td>{{ t.created_at }}</td>
          <td><span class="badge" :class="t.direction === '买入' ? 'badge-buy' : 'badge-sell'">{{ t.direction }}</span></td>
          <td>{{ t.quantity_ton }}</td>
          <td>{{ t.price }}</td>
          <td>{{ t.amount?.toLocaleString() }}</td>
          <td>{{ t.operator || '—' }}</td>
        </tr>
      </tbody>
    </table>
    <div v-else class="empty">暂无交易记录，提交交易后将在此显示</div>
  </div>

  <div v-if="!data" class="loading">加载中...</div>
</div>
</template>
<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'
import * as echarts from 'echarts'
import { useEnergyStore } from '../store/energy'

const store = useEnergyStore()
const data = ref(null)
const chart = ref(null)
const direction = ref('买入')
const qty = ref(100)
const submitting = ref(false)
const msg = ref('')
const ok = ref(true)
let inst = null

const estimate = computed(() => {
  const p = data.value?.current_price || 0
  return Math.round((qty.value || 0) * p * 100) / 100
})

// 真实落库（原实现仅 alert 提示，交易不产生任何记录）
async function trade() {
  msg.value = ''
  if (!qty.value || qty.value <= 0) {
    ok.value = false; msg.value = '请输入大于 0 的交易数量'; return
  }
  submitting.value = true
  try {
    const resp = await store.postJSONRaw('/api/carbon_asset/trading/order', {
      direction: direction.value, quantity_ton: qty.value
    })
    if (resp && resp.code === 0) {
      ok.value = true
      msg.value = resp.data?.message || '交易已提交'
      await load()
    } else {
      ok.value = false
      msg.value = resp?.message || resp?.detail || '交易提交失败（需要 edit_config 权限）'
    }
  } catch (e) {
    ok.value = false
    msg.value = '交易提交失败：' + e.message
  } finally {
    submitting.value = false
  }
}

function renderChart() {
  if (!data.value?.trend?.length || !chart.value) return
  inst = inst || echarts.init(chart.value)
  inst.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: ['碳价', '成交量'], right: 10, textStyle: { fontSize: 11 } },
    grid: { left: 60, right: 60, top: 40, bottom: 40 },
    xAxis: { type: 'category', data: data.value.trend.map(x => x.date) },
    yAxis: [
      { type: 'value', name: '元/吨', scale: true },
      { type: 'value', name: '吨', position: 'right' }
    ],
    series: [
      {
        name: '碳价', type: 'line', data: data.value.trend.map(x => x.price), smooth: true,
        lineStyle: { color: '#0d7377', width: 2 }, itemStyle: { color: '#0d7377' },
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: 'rgba(13,115,119,0.15)' }, { offset: 1, color: 'rgba(13,115,119,0)' }]) }
      },
      { name: '成交量', type: 'bar', yAxisIndex: 1, data: data.value.trend.map(x => x.volume),
        itemStyle: { color: 'rgba(77,166,255,0.35)' }, barMaxWidth: 14 }
    ]
  })
}

async function load() {
  data.value = await store.fetchJSONRaw('/api/carbon_asset/trading')
  nextTick(renderChart)
}

onMounted(load)
</script>
<style scoped>
.page{display:flex;flex-direction:column;gap:16px}
.title{font-size:18px;color:#333}
.kpi-row{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.kpi-card{background:#fff;border:1px solid #e8eaed;border-radius:10px;padding:18px;text-align:center}
.kl{font-size:12px;color:#999}
.kv{font-size:26px;font-weight:700;color:#333;margin-top:6px}
.kv small{font-size:12px;font-weight:400;color:#999}
.kv.up{color:#e74c3c}
.kv.down{color:#00a854}
.kd{font-size:11px;color:#bbb;margin-top:4px}
.section{background:#fff;border:1px solid #e8eaed;border-radius:10px;padding:20px;overflow-x:auto}
h3{font-size:14px;color:#555;margin:0 0 12px}
.trade-row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.sel,.inp{padding:8px 12px;border:1px solid #ddd;border-radius:6px;font-size:13px}
.inp{width:140px}
.hint{font-size:12px;color:#888}
.btn{padding:8px 20px;border:none;border-radius:6px;cursor:pointer}
.btn-primary{background:#0d7377;color:#fff}
.btn:disabled{opacity:0.5;cursor:not-allowed}
.msg{font-size:12px;color:#2e7d32;margin:10px 0 0}
.msg.err{color:#c62828}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:10px 12px;border-bottom:1px solid #f0f0f0;text-align:left}
th{background:#f5f7fa;color:#666;white-space:nowrap}
.badge{padding:2px 10px;border-radius:10px;font-size:11px;font-weight:600}
.badge-buy{background:#fff1f0;color:#e74c3c}
.badge-sell{background:#e6f7ec;color:#00a854}
.empty{text-align:center;padding:36px;color:#aaa;font-size:13px}
.loading{text-align:center;padding:60px;color:#aaa}
</style>
