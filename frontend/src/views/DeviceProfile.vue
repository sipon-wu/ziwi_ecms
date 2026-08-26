<template>
<div class="page">
  <h2 class="title">设备档案</h2>
  <p class="hint">设备档案 = 设备自身信息 + 五类受控属性轴：计量层级(DEVICE_TYPE / GB 17167·ISO 50001 SEU) · 工艺分类 · 输入能源(ENERGY_TYPE / ISO 14001 输入要素) · 输出影响(POLLUTION_TYPE / ISO 14001 输出要素) · 排放源(EMISSION_SOURCE / ISO 14064，由"输入能源"自动推导) · 用能系统(system_id / 物理能耗树 SEU 节点)。其中"输入能源→输出影响/排放源"即设备的输入能耗、输出污染性与碳排放范围。</p>
  <div class="section">
    <div class="toolbar">
      <span class="cnt">共 {{devices.length}} 台设备</span>
      <input class="search" v-model="kw" placeholder="搜索设备名称 / 工艺分类" />
    </div>
    <table v-if="filtered.length">
      <thead><tr>
        <th>ID</th><th>设备名称</th><th>计量层级</th><th>工艺分类</th>
        <th>输入能源</th><th>输出影响</th><th>排放源</th><th>用能系统</th><th>重点级别</th><th>额定(kW)</th><th>操作</th>
      </tr></thead>
      <tbody>
        <tr v-for="d in filtered" :key="d.id">
          <td>{{d.id}}</td>
          <td>{{d.device_name}}</td>
          <td><span class="tag tag-dt">{{dtName(d.device_type)}}</span></td>
          <td>{{d.process_category||'-'}}</td>
          <td>{{enNames(d.input_energy)}}</td>
          <td>{{poNames(d.output_impact)}}</td>
          <td>{{emNames(d.emission_source)}}</td>
          <td><span class="tag tag-sys">{{wcName(d.system_id)}}</span></td>
          <td><span class="tag" :class="'lv-'+(d.impact_level||'')">{{d.impact_level||'-'}}</span></td>
          <td>{{d.rated_power ?? '-'}}</td>
          <td><button class="btn-link" @click="openEdit(d)">编辑</button></td>
        </tr>
      </tbody>
    </table>
    <div v-else class="empty">无匹配设备</div>
  </div>

  <div v-if="editing" class="modal-overlay" @click.self="closeEdit">
    <div class="modal">
      <h3>编辑设备 — {{editing.device_name}}</h3>
      <div class="field"><label>计量层级 (DEVICE_TYPE / GB 17167)</label>
        <select v-model="form.device_type">
          <option v-for="o in dtItems" :key="o.item_key" :value="o.item_key">{{o.item_value}}</option>
        </select>
      </div>
      <div class="field"><label>工艺分类 (process_category)</label><input v-model="form.process_category" placeholder="如 空压机 / 焊接机器人" /></div>
      <div class="field"><label>输入能源 (ENERGY_TYPE，可多选)</label>
        <div class="checks">
          <label v-for="o in enItems" :key="o.item_key" class="chk"><input type="checkbox" :value="o.item_key" v-model="form.inputArr"/>{{o.item_value}}</label>
        </div>
      </div>
      <div class="field"><label>输出影响 (POLLUTION_TYPE，可多选)</label>
        <div class="checks">
          <label v-for="o in poItems" :key="o.item_key" class="chk"><input type="checkbox" :value="o.item_key" v-model="form.outputArr"/>{{o.item_value}}</label>
        </div>
      </div>
      <div class="field"><label>排放源 (EMISSION_SOURCE / ISO 14064，由"输入能源"自动推导)</label>
        <div class="derived">{{emNames(form.inputArr.join(',')) || '—'}}</div>
      </div>
      <div class="field"><label>用能系统 (system_id / 物理能耗树 SEU 节点，按设备物理归属)</label>
        <div class="derived">{{wcName(editing ? editing.system_id : '') || '—'}}</div>
      </div>
      <div class="field"><label>重点级别 (impact_level，自动算可覆盖)</label>
        <select v-model="form.impact_level">
          <option value="高">高（重点用能设备）</option><option value="中">中</option><option value="低">低</option>
        </select>
      </div>
      <div class="field"><label>额定功率 rated_power (kW)</label><input v-model.number="form.rated_power" type="number" step="0.1" /></div>
      <div class="modal-actions">
        <button class="btn btn-outline" @click="closeEdit">取消</button>
        <button class="btn btn-primary" @click="save" :disabled="saving">{{saving?'保存中…':'保存'}}</button>
      </div>
    </div>
  </div>
</div>
</template>
<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useEnergyStore } from '../store/energy'
const store = useEnergyStore()
const devices = ref([])
const dtItems = ref([]), enItems = ref([]), poItems = ref([]), emItems = ref([]), wcMap = ref({})
const editing = ref(null)
const saving = ref(false)
const kw = ref('')
const form = reactive({ device_type:'', process_category:'', inputArr:[], outputArr:[], impact_level:'', rated_power:0 })

async function loadDict(code){ const d = await store.fetchJSONRaw(`/api/dict/items?dict_code=${code}`); return d?.items || [] }
function dtName(k){ const o = dtItems.value.find(x=>x.item_key===k); return o ? o.item_value : (k||'-') }
function enNames(s){ if(!s) return '-'; const arr=s.split(',').filter(Boolean); if(!arr.length) return '-'; return arr.map(k=>{const o=enItems.value.find(x=>x.item_key===k);return o?o.item_value:k}).join('、') }
function poNames(s){ if(!s) return '-'; const arr=s.split(',').filter(Boolean); if(!arr.length) return '-'; return arr.map(k=>{const o=poItems.value.find(x=>x.item_key===k);return o?o.item_value:k}).join('、') }
function emNames(s){ if(!s) return '-'; const arr=s.split(',').filter(Boolean); if(!arr.length) return '-'; return arr.map(k=>{const o=emItems.value.find(x=>x.item_key===k);return o?o.item_value:k}).join('、') }
function wcName(sysid){ if(sysid===null || sysid===undefined || sysid==='') return '-'; const w = wcMap.value[String(sysid)]; return w ? w : ('WC'+sysid) }

const filtered = computed(()=>{
  const k = (kw.value||'').trim().toLowerCase()
  if(!k) return devices.value
  return devices.value.filter(d => (d.device_name||'').toLowerCase().includes(k) || (d.process_category||'').toLowerCase().includes(k))
})

async function loadAll(){
  dtItems.value = await loadDict('DEVICE_TYPE')
  enItems.value = await loadDict('ENERGY_TYPE')
  poItems.value = await loadDict('POLLUTION_TYPE')
  emItems.value = await loadDict('EMISSION_SOURCE')
  const wc = await store.fetchJSONRaw('/api/device/workcenters')
  wcMap.value = {}
  for(const w of (wc?.flat || [])) wcMap.value[String(w.id)] = w.name
  const d = await store.fetchJSONRaw('/api/device/list')
  devices.value = d?.devices || []
}
function openEdit(d){
  editing.value = d
  form.device_type = d.device_type || ''
  form.process_category = d.process_category || ''
  form.inputArr = (d.input_energy||'').split(',').filter(Boolean)
  form.outputArr = (d.output_impact||'').split(',').filter(Boolean)
  form.impact_level = d.impact_level || ''
  form.rated_power = d.rated_power ?? 0
}
function closeEdit(){ editing.value = null }
async function save(){
  saving.value = true
  try{
    const payload = {
      device_type: form.device_type,
      process_category: form.process_category,
      input_energy: form.inputArr.join(','),
      output_impact: form.outputArr.join(','),
      impact_level: form.impact_level,
      rated_power: Number(form.rated_power) || 0,
    }
    const resp = await fetch(`/api/device/${editing.value.id}`, { method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) })
    const j = await resp.json()
    if(resp.ok && j.code === 0){ closeEdit(); await loadAll() }
    else { alert('保存失败：' + (j.message || resp.status)) }
  }catch(e){ alert('保存失败：' + e.message) }
  finally{ saving.value = false }
}
onMounted(loadAll)
</script>
<style scoped>
.page{display:flex;flex-direction:column;gap:14px}
.title{font-size:18px;color:#333;margin:0}
.hint{font-size:12px;color:#888;line-height:1.6;margin:0;background:#f7f9fa;border-left:3px solid #0d7377;padding:8px 12px;border-radius:0 6px 6px 0}
.section{background:#fff;border:1px solid #e8eaed;border-radius:10px;padding:20px}
.toolbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}
.cnt{font-size:12px;color:#888}
.search{padding:6px 12px;border:1px solid #d0d5dd;border-radius:6px;font-size:13px;width:220px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:10px 14px;border-bottom:1px solid #f0f0f0;text-align:left}
th{background:#f5f7fa;color:#666;font-weight:500}
.empty{text-align:center;padding:40px;color:#aaa;font-size:13px}
.tag{display:inline-block;padding:2px 9px;border-radius:10px;font-size:12px;background:#eef2f4;color:#555}
.tag-dt{background:#e3f2f1;color:#0d7377;font-weight:500}
.tag-sys{background:#ede7f6;color:#6a3ea1;font-weight:500}
.lv-高{background:#fff1f0;color:#e74c3c}
.lv-中{background:#fff7e6;color:#f39c12}
.lv-低{background:#e6f7ec;color:#00a854}
.btn{padding:6px 16px;border:none;border-radius:6px;cursor:pointer}.btn-sm{padding:4px 10px;font-size:11px}
.btn-primary{background:#0d7377;color:#fff}.btn-outline{background:#fff;color:#0d7377;border:1px solid #0d7377}
.btn-primary:disabled{opacity:.6;cursor:default}
.btn-link{background:none;border:none;color:#0d7377;cursor:pointer;font-size:12px;text-decoration:underline}
.field{margin-bottom:12px}.field label{display:block;font-size:12px;color:#555;margin-bottom:4px}
.field input,.field select{width:100%;padding:8px 10px;border:1px solid #d0d5dd;border-radius:6px;font-size:13px;box-sizing:border-box}
.derived{width:100%;padding:8px 10px;border:1px dashed #cfd8dc;background:#f7f9fa;border-radius:6px;font-size:13px;color:#556;box-sizing:border-box}
.checks{display:flex;flex-wrap:wrap;gap:10px 16px;padding:6px 0}
.chk{display:flex;align-items:center;gap:5px;font-size:13px;color:#444;cursor:pointer}
.modal-overlay{position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.4);display:flex;align-items:center;justify-content:center;z-index:100}
.modal{background:#fff;border-radius:12px;padding:24px;width:440px;max-width:92vw;max-height:88vh;overflow:auto}
.modal h3{margin:0 0 16px;font-size:16px}
.modal-actions{display:flex;gap:10px;justify-content:flex-end;margin-top:16px}
</style>
