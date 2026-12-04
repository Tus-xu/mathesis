<template>
  <span
    class="pc-brand-mark"
    :style="{ width: `${size}px`, height: `${size}px`, fontSize: `${Math.round(size * 0.52)}px` }"
    aria-hidden="true"
  >π</span>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ size?: number }>(), { size: 34 })
</script>

<style scoped>
.pc-brand-mark {
  display: inline-grid;
  place-items: center;
  flex: none;
  border-radius: 10px;
  background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 50%, #06b6d4 100%);
  color: #fff;
  font-family: Georgia, 'Times New Roman', serif;
  font-style: italic;
  font-weight: 700;
  line-height: 1;
  box-shadow: 0 8px 20px -10px rgba(79, 70, 229, 0.55);
}
</style>
