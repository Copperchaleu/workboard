import { createApp } from 'vue';
import { ElAlert, ElAutocomplete, ElButton, ElCheckbox, ElConfigProvider, ElDatePicker, ElDialog, ElDrawer,
  ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon, ElInput, ElInputNumber,
  ElLoading, ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSegmented, ElSelect, ElSkeleton, ElTabPane,
  ElTable, ElTableColumn, ElTabs, ElTag } from 'element-plus';
import 'element-plus/dist/index.css';
import './theme.css';
import App from './App.vue';

const components = { ElAlert, ElAutocomplete, ElButton, ElCheckbox, ElConfigProvider, ElDatePicker, ElDialog, ElDrawer,
  ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon, ElInput, ElInputNumber,
  ElOption, ElPagination, ElRadioButton, ElRadioGroup, ElSegmented, ElSelect, ElSkeleton, ElTabPane,
  ElTable, ElTableColumn, ElTabs, ElTag };

const app=createApp(App);
for (const [name,component] of Object.entries(components)) app.component(name,component);
app.use(ElLoading).mount('#root');
