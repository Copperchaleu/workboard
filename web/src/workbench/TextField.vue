<script setup lang="ts">
import { computed } from 'vue';
const model = defineModel<string>({default: ''});
const props = withDefaults(defineProps<{ choices?: (string | null | undefined)[]; loadChoices?: () => Promise<string[]>;
  label: string; placeholder?: string; disabled?: boolean; maxlength?: number; triggerOnFocus?:boolean }>(), {triggerOnFocus:true});
const values = computed(() => [...new Set((props.choices ?? []).filter((value): value is string => Boolean(value?.trim())))]);
let latestSearch = 0;
async function suggestions(query: string, done: (items: {value: string}[]) => void) {
  const search = ++latestSearch;
  const choices = props.loadChoices ? [...new Set([...await props.loadChoices(), ...values.value])] : values.value;
  if (search !== latestSearch) return;
  const key = query.normalize('NFC').trim().toLocaleLowerCase();
  done(choices.filter(value => value.normalize('NFC').toLocaleLowerCase().includes(key)).slice(0, 16).map(value => ({value})));
}
</script>

<template>
  <el-autocomplete v-model="model" :aria-label="label" :fetch-suggestions="suggestions" :placeholder="placeholder"
    :maxlength="maxlength" :debounce="100" :disabled="disabled" :trigger-on-focus="triggerOnFocus" fit-input-width clearable class="field-control">
    <template v-if="$slots.prefix" #prefix><slot name="prefix" /></template>
  </el-autocomplete>
</template>
