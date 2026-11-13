<script setup>
import {ref,computed,onMounted,onBeforeUnmount,watch} from 'vue'
import {Download,Upload,RefreshCw,Database,Archive,FolderOpen,ChevronLeft,ChevronRight} from 'lucide-vue-next'
import {api,upload,action,notify,fmt,date,query,datasetStatusNames,sourceName} from '../api'
const props=defineProps({selected:String})
const emit=defineEmits(['navigate'])
const datasets=ref([]),selectedId=ref(''),showArchived=ref(false),loading=ref(true),busy=ref(false)
const importing=ref(false),importMode=ref('online'),file=ref(null)
const form=ref({name:'',selector:'latest',value:'',list_id:'',list_date:''})
const search=ref(''),page=ref(1),members=ref({items:[],total:0,page:1,page_size:50})
const selected=computed(()=>datasets.value.find(item=>item.id===selectedId.value))
const visible=computed(()=>datasets.value.filter(item=>showArchived.value||!item.archived))
const pages=computed(()=>Math.max(1,Math.ceil(members.value.total/50)))
const ready=computed(()=>datasets.value.filter(item=>item.status==='completed'&&!item.archived))
async function load({background=false}={}){
 const previous=selected.value?.status
 await action(async()=>{
  datasets.value=await api('/datasets')
  if(!selectedId.value&&datasets.value.length)selectedId.value=props.selected||datasets.value[0].id
  else if(previous!=='completed'&&selected.value?.status==='completed')await loadMembers()
 },{clearError:!background})
 loading.value=false
}
async function loadMembers(){
 if(selected.value?.status!=='completed'){members.value={items:[],total:0,page:1,page_size:50};return}
 await action(async()=>members.value=await api('/datasets/'+selectedId.value+'/members'+query({query:search.value,page:page.value,page_size:50})))
}
function searchMembers(){page.value=1;loadMembers()}
function changePage(next){page.value=next;loadMembers()}
function openImport(){form.value={name:'',selector:'latest',value:'',list_id:'',list_date:''};file.value=null;importMode.value='online';importing.value=true}
async function submitImport(){
 busy.value=true
 await action(async()=>{
  const result=importMode.value==='online'
   ?await api('/datasets/tranco',{method:'POST',body:{name:form.value.name||undefined,selector:form.value.selector,value:form.value.selector==='latest'?undefined:form.value.value}})
   :await upload('/datasets/upload'+query({filename:file.value.name,name:form.value.name,list_id:form.value.list_id,list_date:form.value.list_date}),file.value)
  importing.value=false
  await load()
  selectedId.value=result.id
  notify(result.reused?'这个榜单版本已导入，已打开现有数据集。':result.status==='failed'?'导入未完成，请查看下方的错误说明。':'导入任务已创建，完成后即可选择这个数据集进行测量。')
 })
 busy.value=false
}
async function archive(item){await action(async()=>{await api('/datasets/'+item.id,{method:'PATCH',body:{archived:!item.archived}});await load();notify(item.archived?'数据集已恢复。':'数据集已归档，历史实验不会受到影响。')})}
watch(()=>props.selected,value=>{if(value)selectedId.value=value})
watch(selectedId,()=>{search.value='';page.value=1;loadMembers()})
let timer
onMounted(()=>{load();timer=setInterval(()=>{if(datasets.value.some(item=>['importing'].includes(item.status)))load({background:true})},3000)})
onBeforeUnmount(()=>clearInterval(timer))
</script>
<template>
 <div class="page-heading"><div><h1>数据集管理</h1><p>导入 Tranco 排名列表，按数据集版本选择需要测量的域名。</p></div><button class="primary" @click="openImport"><Download :size="17"/>导入数据集</button></div>
 <div class="metric-grid compact dataset-metrics">
  <article class="metric-card"><div class="metric-label">可用数据集 <Database :size="17"/></div><strong>{{ready.length}}<span>个</span></strong><small>导入完成且未归档的数据集可以用于创建实验。</small></article>
  <article class="metric-card"><div class="metric-label">当前数据集域名数</div><strong>{{selected?.status==='completed'?fmt(selected.count,0):'—'}}</strong><small>{{selected?selected.name:'请先导入或选择一个数据集。'}}</small></article>
 </div>
 <section class="panel no-padding"><div class="section-head panel-toolbar"><div><h2>数据集版本</h2><p>Tranco 榜单提供域名及其排名。每份列表都保留独立的版本信息。</p></div><div class="button-row"><label class="check-label"><input type="checkbox" v-model="showArchived">显示已归档的数据集</label><button class="text-button" @click="load"><RefreshCw :size="15"/>刷新</button></div></div>
  <div class="table-wrap"><table class="dataset-version-table"><thead><tr><th>数据集</th><th>来源与版本</th><th>域名数</th><th>状态</th><th>导入时间</th><th>操作</th></tr></thead><tbody>
   <tr v-for="item in visible" :key="item.id" :class="{'selected-row':item.id===selectedId}"><td><button class="text-button strong" @click="selectedId=item.id">{{item.name}}</button><small v-if="item.archived" class="block">已归档</small></td><td>{{sourceName(item.source)}}<small class="block">列表编号：{{item.list_id||'未提供'}} · 日期：{{item.list_date||'未提供'}}</small></td><td>{{fmt(item.count,0)}}</td><td><span class="badge" :class="item.archived?'stopped':item.status==='completed'?'completed':item.status==='failed'?'failed':'running'">{{item.archived?'已归档':datasetStatusNames[item.status]}}</span></td><td class="nowrap">{{date(item.created_at)}}</td><td><div class="button-row"><button class="small-button" @click="selectedId=item.id"><FolderOpen :size="13"/>查看</button><button class="small-button" @click="archive(item)"><Archive :size="13"/>{{item.archived?'恢复':'归档'}}</button></div></td></tr>
  </tbody></table></div><div v-if="loading" class="empty" role="status">正在加载数据集。</div><div v-else-if="!visible.length" class="empty">暂无数据集。请导入 Tranco 列表或上传 CSV、ZIP 文件。</div>
 </section>
 <section v-if="selected" class="panel"><div class="section-head"><div><h2>{{selected.name}}</h2><p>列表编号：{{selected.list_id||'未提供'}}；列表日期：{{selected.list_date||'未提供'}}。</p></div><span class="badge" :class="selected.archived?'stopped':selected.status==='completed'?'completed':'pending'">{{selected.archived?'已归档':datasetStatusNames[selected.status]}}</span></div>
  <p v-if="selected.error" class="error-box">{{selected.error}}</p><div class="button-row dataset-actions"><button v-if="selected.status==='completed'&&!selected.archived" class="primary" @click="emit('navigate','tasks','new-'+selected.id)">使用此数据集创建实验</button><button v-if="selected.status==='failed'" class="secondary" @click="action(async()=>{await api('/datasets/'+selected.id+'/retry',{method:'POST'});await load()})">重新导入</button></div>
  <template v-if="selected.status==='completed'"><form class="filters record-filters" @submit.prevent="searchMembers"><input v-model="search" placeholder="输入域名进行搜索" aria-label="搜索数据集域名"><button class="secondary">搜索域名</button><span class="muted">共找到 {{fmt(members.total,0)}} 个域名。</span></form><div class="table-wrap"><table><thead><tr><th>排名</th><th>域名</th><th>测量网址</th><th></th></tr></thead><tbody><tr v-for="item in members.items" :key="item.domain"><td>{{fmt(item.rank,0)}}</td><td class="mono">{{item.domain}}</td><td class="mono">{{item.url}}</td><td><button class="text-button" @click="emit('navigate','site',item.domain)">查看测量记录</button></td></tr></tbody></table></div><div v-if="!members.items.length" class="empty">没有找到符合条件的域名。</div><div class="pagination"><span>第 {{page}} / {{pages}} 页，每页显示 50 个域名。</span><div class="button-row"><button class="secondary" :disabled="page<=1" @click="changePage(page-1)"><ChevronLeft :size="15"/>上一页</button><button class="secondary" :disabled="page>=pages" @click="changePage(page+1)">下一页<ChevronRight :size="15"/></button></div></div></template>
  <div v-else-if="selected.status!=='failed'" class="empty" role="status">数据集正在导入。完成后会自动显示域名列表，离开此页面不会中断导入。</div>
 </section>
 <div v-if="importing" class="modal-backdrop"><form class="dialog wide" role="dialog" aria-label="导入数据集" @submit.prevent="submitImport"><div class="section-head"><h2>导入数据集</h2><button type="button" class="icon-button" aria-label="关闭数据集导入" @click="importing=false">✕</button></div><div class="segmented"><button type="button" :class="{active:importMode==='online'}" @click="importMode='online'">从 Tranco 下载</button><button type="button" :class="{active:importMode==='file'}" @click="importMode='file'">上传 CSV 或 ZIP</button></div><div class="form-grid two"><label class="span-two">数据集名称（可选）<input v-model="form.name" maxlength="100" placeholder="留空时使用来源与版本自动命名"></label><template v-if="importMode==='online'"><label>选择列表版本<select v-model="form.selector" @change="form.value=''"><option value="latest">最新列表</option><option value="date">指定日期</option><option value="id">指定列表编号</option></select></label><label v-if="form.selector==='date'">列表日期<input type="date" v-model="form.value" required></label><label v-if="form.selector==='id'">列表编号<input v-model="form.value" required placeholder="输入 Tranco 列表编号"></label></template><template v-else><label class="span-two file-upload">选择 CSV 或 ZIP 文件<input type="file" accept=".csv,.zip" @change="file=$event.target.files[0]||null" required></label><label>列表编号（可选）<input v-model="form.list_id" placeholder="仅在已知来源版本时填写"></label><label>列表日期（可选）<input type="date" v-model="form.list_date"></label></template></div><p class="help">每条记录包含排名和域名，例如“1,example.com”。系统会保留数据集来源和版本信息，并在创建实验时按排名选取前 N 个域名。</p><p v-if="importMode==='online'" class="help">系统将在后台下载并导入完整列表。导入过程中可以继续查看其他实验。</p><div class="dialog-actions"><button type="button" class="secondary" @click="importing=false">取消</button><button class="primary" :disabled="busy||(importMode==='file'&&!file)">{{busy?'正在提交…':'开始导入'}}</button></div></form></div>
</template>
