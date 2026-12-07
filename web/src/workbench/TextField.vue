<script setup lang="ts">
import { computed } from 'vue';
const model = defineModel<string>({default: ''});
const props = defineProps<{ choices?: (string | null | undefined)[]; label: string; placeholder?: string; disabled?: boolean; maxlength?: number }>();
const values = computed(() => [...new Set((props.choices ?? []).filter((value): value is string => Boolean(value?.trim())))]);
function suggestions(query: string, done: (items: {value: string}[]) => void) {
  const key = query.normalize('NFC').trim().toLocaleLowerCase();
  done(values.value.filter(value => value.normalize('NFC').toLocaleLowerCase().includes(key)).slice(0, 16).map(value => ({value})));
}
</script>

<template>
  <el-autocomplete v-model="model" :aria-label="label" :fetch-suggestions="suggestions" :placeholder="placeholder"
    :maxlength="maxlength" :debounce="100" :disabled="disabled" fit-input-width clearable class="field-control" />
</template>
