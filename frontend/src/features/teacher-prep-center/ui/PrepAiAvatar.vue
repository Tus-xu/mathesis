<template>
  <span
    class="pc-ai-avatar"
    :style="{ width: `${size}px`, height: `${size}px`, fontSize: `${Math.round(size * 0.5)}px` }"
    aria-hidden="true"
  >π<span class="pc-ai-avatar__spark" /></span>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 32 })
</script>

<style scoped>
.pc-ai-avatar {
  position: relative;
  display: inline-grid;
  place-items: center;
  flex: none;
  border-radius: 9px;
  background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 52%, #06b6d4 100%);
  color: #fff;
  font-family: Georgia, 'Times New Roman', serif;
  font-style: italic;
  font-weight: 700;
  line-height: 1;
  box-shadow: 0 8px 20px -12px rgba(79, 70, 229, 0.6);
}
.pc-ai-avatar__spark {
  position: absolute;
  right: 4px;
  top: 4px;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: #fff;
  opacity: 0.9;
}
</style>
