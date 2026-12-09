<script setup lang="ts">
import type { Todo } from './types';

defineProps<{items:Todo[]; disabled?:boolean; day:string}>();
defineEmits<{open:[task:Todo]; toggle:[task:Todo]}>();
</script>

<template>
  <ul class="todo-subtasks" aria-label="子项">
    <li v-for="item in items" :key="item.id" :class="{'subtask-finished':item.done}">
      <el-checkbox :model-value="item.done" :disabled="disabled" :aria-label="`${item.done ? '撤销完成' : '标为完成'} ${item.title}`"
        @change="$emit('toggle',item)" />
      <button type="button" class="subtask-title" @click="$emit('open',item)">{{ item.title }}</button>
      <time v-if="item.due_date" :datetime="item.due_date" :class="!item.done && item.due_date < day ? 'subtask-overdue' : 'muted'">{{ item.due_date }}</time>
    </li>
  </ul>
</template>

<style scoped>
.todo-subtasks { padding:0 0 0 10px; margin:0; list-style:none; border-left:2px solid var(--el-border-color-light); }
.todo-subtasks li { display:grid; grid-template-columns:20px minmax(0,1fr) auto; gap:6px 9px; align-items:center; min-height:34px; }
.todo-subtasks .el-checkbox { margin-right:0; }
.subtask-title { padding:0; border:0; background:none; color:var(--el-text-color-primary); font:inherit;
  text-align:left; overflow-wrap:anywhere; cursor:pointer; }
.subtask-title:hover { color:var(--el-color-primary); }
.subtask-finished .subtask-title { text-decoration:line-through; color:var(--el-text-color-secondary); }
.todo-subtasks time { font-size:.82rem; white-space:nowrap; }
.subtask-overdue { color:var(--warning); }
</style>
