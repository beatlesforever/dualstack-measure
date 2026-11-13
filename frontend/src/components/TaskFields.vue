<script setup>
defineProps({model:Object})
</script>
<template>
  <div class="form-grid">
    <label>测量轮数<input type="number" min="1" max="100" v-model.number="model.rounds" required></label>
    <label>每轮间隔 / 秒<input type="number" min="0" max="86400" v-model.number="model.interval_seconds" required></label>
    <label>同时测量域名数<input type="number" min="1" max="8" v-model.number="model.concurrency" required></label>
    <label>DNS 超时 / 秒<input type="number" min="0.1" max="30" step="0.1" v-model.number="model.dns_timeout_seconds" required></label>
    <label>连接超时 / 秒<input type="number" min="0.1" max="60" step="0.1" v-model.number="model.connect_timeout_seconds" required></label>
    <label>请求总超时 / 秒<input type="number" min="0.1" max="120" step="0.1" v-model.number="model.request_timeout_seconds" required></label>
    <label>地址测量模式<select v-model="model.address_mode"><option value="first">每次解析的首个地址</option><option value="all">测量全部解析地址</option></select></label>
    <label>失败重试次数<input type="number" min="0" max="3" v-model.number="model.retries" required></label>
    <label>测量网络标签<input v-model="model.network_label" required placeholder="如 校园网 WLAN"></label>
  </div>
  <p class="help">每轮结束后，系统会等待设定的时间，再开始下一轮。同一域名的 IPv4 和 IPv6 会依次测量。协议对比使用首个地址的首次请求结果，其他地址和重试另行统计。</p>
</template>
