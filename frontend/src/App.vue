<template>
  <router-view />
</template>

<script setup>
import { onMounted } from 'vue'
import { useBrandStore } from './store/brand'
const brand = useBrandStore()
onMounted(() => { brand.load() })
</script>

<style>
*{margin:0;padding:0;box-sizing:border-box}
body{
  font-family: -apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;
  background:#f0f2f5;color:#333;
}
::-webkit-scrollbar{width:6px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:#c0c4cc;border-radius:3px}
</style>
