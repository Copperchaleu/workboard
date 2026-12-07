<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { dialNumbers } from '../contact-phone';

const props = defineProps<{value:string; label:string}>();
const numbers = computed(() => dialNumbers(props.value));
const open = ref(false);
const number = ref('');
const image = ref('');
const error = ref(false);

function show() {
  number.value = numbers.value[0] ?? '';
  open.value = Boolean(number.value);
}
watch([open, number], async ([visible, phone], _previous, onCleanup) => {
  image.value = '';
  error.value = false;
  if (!visible || !phone) return;
  const request = new AbortController();
  onCleanup(() => request.abort());
  try {
    const {toDataURL} = await import('qrcode');
    const code = await toDataURL('tel:' + phone, {width:210,margin:4});
    if (!request.signal.aborted) image.value = code;
  } catch {
    if (!request.signal.aborted) error.value = true;
  }
});
</script>

<template>
  <el-button v-if="numbers.length" type="primary" link aria-haspopup="dialog" :aria-label="'查看' + label + '拨号二维码'"
    @click="show">拨号二维码</el-button>
  <el-dialog v-model="open" :title="label + '拨号二维码'" width="min(94vw, 360px)" append-to-body destroy-on-close>
    <div class="stack dial-code" v-loading="!image && !error">
      <el-select v-if="numbers.length > 1" v-model="number" aria-label="电话号码" class="field-control">
        <el-option v-for="option in numbers" :key="option" :value="option" :label="option" />
      </el-select>
      <img v-if="image" :src="image" :alt="'拨打 ' + number + ' 的二维码'" width="210" height="210" />
      <p v-if="error" class="muted">二维码未能生成。可直接点击号码拨打。</p>
      <a :href="'tel:' + number">{{ number }}</a>
      <p v-if="image" class="muted">用手机相机扫码后确认拨打。</p>
    </div>
  </el-dialog>
</template>

<style scoped>
.dial-code { text-align: center; min-height: 230px; }
.dial-code img { display: block; margin-inline: auto; }
.dial-code p { margin: 0; }
</style>
