import {ref} from 'vue'

export const notice = ref('')
export const failure = ref('')
let noticeTimer

export function notify(message) {
  notice.value = message
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => notice.value = '', 4500)
}

export async function api(path, options = {}) {
  const response = await fetch('/api' + path, {
    ...options,
    headers: {'Content-Type': 'application/json'},
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  })
  const result = await response.json()
  if (!response.ok) {
    const message = Array.isArray(result.detail) ? result.detail.map(item => item.msg.replace(/^Value error, /,'')).join('；') : result.detail
    throw new Error(message || '请求未完成')
  }
  return result
}

// 操作错误在界面呈现，不把未完成的操作显示成成功。
// 自动刷新保留操作错误，只有用户发起下一次操作时才清除。
export async function action(work, {clearError=true} = {}) {
  if (clearError) failure.value = ''
  try { return await work() }
  catch (error) { failure.value = error.message; return null }
}

export const statusNames = {pending:'待执行', running:'运行中', stopping:'正在停止', completed:'已完成', stopped:'已停止', interrupted:'已中断', failed:'执行失败'}
export const outcomeNames = {success:'访问成功', timeout:'请求超时', tcp_error:'TCP 失败', tls_error:'TLS 失败', http_error:'HTTP 错误', transfer_error:'传输中断', dns_no_record:'无地址记录', dns_nxdomain:'域名不存在', dns_timeout:'DNS 超时', dns_resolver_error:'DNS 错误'}
export const fmt = (number, digits=1) => number == null ? '—' : Number(number).toLocaleString('zh-CN',{maximumFractionDigits:digits})
export const percent = value => value == null ? '—' : fmt(value)+'%'
export const duration = value => value == null ? '—' : fmt(value)+' ms'
export const dnsNames = {ok:'解析成功',no_record:'无地址记录',nxdomain:'域名不存在',timeout:'解析超时',resolver_error:'解析失败'}
export const date = value => value ? new Date(value).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}) : '—'
export const shortTime = value => value ? new Date(value).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}) : '—'
export function query(values) {
  const parameters = new URLSearchParams()
  Object.entries(values).forEach(([key,value]) => (Array.isArray(value)?value:[value]).forEach(item => {if(item !== '' && item != null) parameters.append(key,item)}))
  return '?' + parameters.toString()
}
export function downloadText(name, text, type='text/csv;charset=utf-8') {
  const url = URL.createObjectURL(new Blob([text],{type}))
  const link=document.createElement('a'); link.href=url; link.download=name; link.click(); URL.revokeObjectURL(url)
}

// 上传文件时直接发送二进制内容，不将 CSV 或 ZIP 转成 JSON。
export async function upload(path,file){
 const response=await fetch('/api'+path,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file})
 const result=await response.json()
 if(!response.ok)throw new Error(Array.isArray(result.detail)?result.detail.map(item=>item.msg.replace(/^Value error, /,'')).join('；'):result.detail)
 return result
}
export const datasetStatusNames={importing:'正在导入',completed:'可用',failed:'导入失败'}

export const sourceName = value => ({tranco:'Tranco',upload:'文件导入',legacy:'历史实验'}[value]||value||'历史实验')
