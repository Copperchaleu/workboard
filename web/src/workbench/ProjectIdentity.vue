<script setup lang="ts">
defineProps<{ company?: string | null; title?: string | null; href?: string }>();
</script>

<template>
  <dl class="project-identity">
    <div><dt>对方单位</dt><dd class="counterparty-name">{{ company || '—' }}</dd></div>
    <div><dt>项目名称</dt><dd>
      <a v-if="title && href" class="table-title" :href="href">{{ title }}</a>
      <template v-else>{{ title || '—' }}</template>
    </dd></div>
  </dl>
</template>
