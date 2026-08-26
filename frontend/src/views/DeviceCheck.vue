<template>
<div class="page">
  <h2 class="title">数据质量校验</h2>
  <p class="sub">基于额定功率与逐时能耗比对，识别物理不可能 / 负荷率异常 / 计量归属可疑的设备（对齐 ISO 50001 监视测量）</p>

  <div class="cards">
    <div class="card"><div class="num">{{summary.total_checked||0}}</div><div class="lbl">已校核设备</div></div>
    <div class="card warn"><div class="num">{{summary.flagged_devices||0}}</div><div class="lbl">异常设备</div></div>
    <div class="card a"><div class="num">{{summary.flag_a||0}}</div><div class="lbl">A·单点超额定</div></div>
    <div class="card b"><div class="num">{{summary.flag_b||0}}</div><div class="lbl">B·负荷率异常</div></div>
    <div class="card c"><div class="num">{{summary.flag_c||0}}</div><div class="lbl">C·归属可疑</div></div>
  </div>

  <div class="toolbar">
    <label class="chk"><input type="checkbox" v-model="onlyFlagged" /> 仅看异常</label>
    <span class="hint">规则 A：单点功率&gt;额定功率｜B：负荷率&gt;100%或&lt;10%｜C：占工作中心能耗&gt;90%</span>
  </div>

  <table v-if="filtered.length">
    <thead><tr>
      <th>设备</th><th>工作中心</th><th>额定功率(kW)</th><th>最大功率(kW)</th>
      <th>平均功率(kW)</th><th>总能耗(kWh)</th><th>负荷率</th><th>标记</th><th>建议</th>
    </tr></thead>
    <tbody>
      <tr v-for="it in filtered" :key="it.device_id">
        <td>{{it.device_name}}</td>
        <td>{{it.work_center_name}}</td>
        <td>{{it.rated_power}}</td>
        <td>{{it.max_power_kw}}</td>
        <td>{{it.avg_power_kw}}</td>
        <td>{{it.total_kwh}}</td>
        <td>{{it.load_factor==null?'—':(it.load_factor*100).toFixed(0)+'%'}}</td>
        <td>
          <span v-for="f in it.flags" :key="f" class="flag" :class="'f'+f">{{f}}</span>
          <span v-if="!it.flags.length" class="flag fnone">缺额定</span>
        </td>
        <td class="sug">{{it.suggestion||'—'}}</td>
      </tr>
    </tbody>
  </table>
  <div v-else class="empty">{{loading?'校验中…':'无异常设备'}}</div>
</div>
</template>
<script setup>
import { ref, computed, onMounted } from 'vue'

const items = ref([])
const summary = ref({})
const loading = ref(false)
const onlyFlagged = ref(true)

const filtered = computed(() => {
  if (!onlyFlagged.value) return items.value
  return items.value.filter(it => it.flags.length > 0)
})

async function load() {
  loading.value = true
  try {
    const d = await fetch('/api/device/energy_check').then(r => r.json())
    if (d.code === 0) {
      items.value = d.data.items || []
      summary.value = d.data.summary || {}
    }
  } catch (e) {
    console.error(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>
<style scoped>
.page{display:flex;flex-direction:column;gap:16px}
.title{font-size:18px;color:#333;margin:0}
.sub{font-size:12px;color:#888;margin:0}
.cards{display:flex;gap:12px;flex-wrap:wrap}
.card{flex:1;min-width:120px;background:#fff;border:1px solid #e8eaed;border-radius:10px;padding:14px 16px;text-align:center}
.card .num{font-size:24px;font-weight:600;color:#333}
.card .lbl{font-size:12px;color:#888;margin-top:4px}
.card.warn .num{color:#dc3545}
.card.a .num{color:#fd7e14}
.card.b .num{color:#e0a800}
.card.c .num{color:#0d7377}
.toolbar{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.chk{font-size:13px;color:#555;display:flex;align-items:center;gap:6px;cursor:pointer}
.hint{font-size:11px;color:#aaa}
table{width:100%;border-collapse:collapse;font-size:13px;background:#fff;border:1px solid #e8eaed;border-radius:10px;overflow:hidden}
th,td{padding:9px 12px;border-bottom:1px solid #f0f0f0;text-align:left;vertical-align:top}
th{background:#f5f7fa;color:#666;font-weight:500}
.sug{color:#d9534f;font-size:12px;max-width:280px}
.flag{display:inline-block;width:18px;height:18px;line-height:18px;text-align:center;border-radius:4px;color:#fff;font-size:11px;font-weight:600;margin-right:3px}
.fA{background:#fd7e14}.fB{background:#e0a800}.fC{background:#0d7377}
.fnone{background:#adb5bd}
.empty{text-align:center;padding:40px;color:#aaa;font-size:13px}
</style>
