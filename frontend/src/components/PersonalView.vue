<script setup>
defineProps({ user: { type: Object, default: null } })
</script>

<template>
  <div class="personal-view" aria-label="个人信息"></div>
</template>

<style scoped>
.personal-view { flex: 1; min-height: 0; background: #fff; }
</style>
