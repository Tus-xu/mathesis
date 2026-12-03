<template>
  <div class="pc-ambient" aria-hidden="true">
    <span class="pc-ambient__b1" />
    <span class="pc-ambient__b2" />
    <span class="pc-ambient__b3" />
  </div>
</template>

<style scoped>
.pc-ambient {
  position: fixed;
  inset: 0;
  z-index: 0;
  pointer-events: none;
  overflow: hidden;
}
.pc-ambient__b1,
.pc-ambient__b2,
.pc-ambient__b3 {
  position: absolute;
  border-radius: 50%;
  filter: blur(70px);
}
.pc-ambient__b1 {
  width: 420px;
  height: 420px;
  left: -80px;
  top: -120px;
  background: var(--pc-ambient-indigo, rgba(99, 102, 241, 0.1));
}
.pc-ambient__b2 {
  width: 380px;
  height: 380px;
  right: -60px;
  top: 80px;
  background: var(--pc-ambient-cyan, rgba(6, 182, 212, 0.08));
  filter: blur(80px);
}
.pc-ambient__b3 {
  width: 460px;
  height: 460px;
  left: 26%;
  bottom: -220px;
  background: var(--pc-ambient-violet, rgba(124, 58, 237, 0.07));
  filter: blur(80px);
}
</style>
