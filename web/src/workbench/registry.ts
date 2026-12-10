export type EntityKind = 'company' | 'person';
export type RegistrySection = 'information' | 'relations' | 'files' | 'history';
export const registryTabs = {companies:'公司列表',people:'人员列表',graph:'图谱'} as const;
export type RegistryTab = keyof typeof registryTabs;
export interface RegistryLocation { tab?:RegistryTab; focusId?:number; asOf?:string }
export interface RegistryListFilters { query:string; category:'all'|'managed'|'related'; includeArchived:boolean; page:number }
export type RelationType = 'shareholding' | 'legal_representative' | 'position' | 'branch';
export type RelationGroup = 'equity' | 'people' | 'branch';

export const relations: Record<RelationType, {label:string; group:RelationGroup; from:string; to:string}> = {
  shareholding:{label:'持股',group:'equity',from:'股东',to:'被持股公司'},
  legal_representative:{label:'法定代表人',group:'people',from:'任职人员',to:'任职公司'},
  position:{label:'任职',group:'people',from:'任职人员',to:'任职公司'},
  branch:{label:'分支机构',group:'branch',from:'总公司',to:'分支机构'},
};
export const relationGroups: Record<RelationGroup,string> = {equity:'股权',people:'任职',branch:'分支机构'};
export const companyInfoGroups = {basic:'基本信息与经营',equity:'股权与投资',capital:'资本与出资',officers:'董监高与法定代表人'} as const;
export type CompanyInfoGroup = keyof typeof companyInfoGroups;
export const companyFields = [
  {key:'taxpayer_id',label:'纳税人识别编号',group:'basic',max:200},
  {key:'credit_code',label:'统一社会信用代码',group:'basic',max:18},
  {key:'enterprise_level',label:'企业级次',group:'basic',max:200,suggest:true},
  {key:'industrial_track',label:'所属赛道',group:'basic',max:200,suggest:true},
  {key:'industry',label:'所属行业',group:'basic',max:200,suggest:true},
  {key:'founded_on',label:'注册日期',group:'basic',input:'date'},
  {key:'registered_region',label:'注册省市',group:'basic',max:200,suggest:true},
  {key:'status',label:'登记状态',group:'basic',max:200,suggest:true},
  {key:'organization_type',label:'企业类型',group:'basic',max:200,suggest:true},
  {key:'approved_on',label:'核准日期',group:'basic',input:'date'},
  {key:'term_start',label:'营业期限起',group:'basic',input:'date'},
  {key:'term_end',label:'营业期限止',group:'basic',input:'date'},
  {key:'authority',label:'登记机关',group:'basic',max:200,suggest:true},
  {key:'address',label:'注册地址',group:'basic',max:1000,wide:true,placeholder:'与公司章程保持一致'},
  {key:'operating_address',label:'实际经营地址',group:'basic',max:1000,wide:true},
  {key:'main_business',label:'主营业务',group:'basic',input:'textarea',max:1000,wide:true,placeholder:'用一到两句话填写'},
  {key:'business_scope',label:'经营范围',group:'basic',input:'textarea',max:10000,wide:true},
  {key:'holding_method',label:'空天院持股方式',group:'equity',max:200,suggest:true},
  {key:'penetrated_shareholding_ratio',label:'穿透后中科星图直接和间接【持股】比例',group:'equity',input:'percent',max:16,wide:true,placeholder:'填写已核对的百分比数值'},
  {key:'equity_acquisition_method',label:'股权获取方式',group:'equity',max:200,suggest:true},
  {key:'upper_control_method',label:'上级企业控股方式',group:'equity',max:200,suggest:true},
  {key:'initial_investment_date',label:'初始投资日期',group:'equity',input:'date'},
  {key:'registered_capital_wan',label:'注册资本（万元）',group:'capital',input:'amount',max:64},
  {key:'paid_in_capital_wan',label:'实收资本（万元）',group:'capital',input:'amount',max:64},
  {key:'currency',label:'币种',group:'capital',max:200,suggest:true},
  {key:'contribution_method',label:'出资形式',group:'capital',max:200,suggest:true},
  {key:'our_subscribed_capital_wan',label:'我方认缴注册资本（万元）',group:'capital',input:'amount',max:64},
  {key:'our_paid_in_capital_wan',label:'我方实缴注册资本（万元）',group:'capital',input:'amount',max:64},
  {key:'charter_contribution_schedule',label:'《公司章程》中约定的出资时间',group:'capital',input:'textarea',max:1000,wide:true,placeholder:'填写约定日期或各期出资时间'},
  {key:'registered_capital',label:'登记注册资本原文',group:'capital',max:200},
  {key:'officer_status',label:'董监高、法定代表人任职状态',group:'officers',max:200,suggest:true,wide:true},
] as const;
export type CompanyField = typeof companyFields[number]['key'];
type CompanyFieldDefinition = {key:CompanyField; label:string; input?:'date'|'textarea'|'amount'|'percent';
  max?:number; wide?:boolean; suggest?:boolean; placeholder?:string};
export function companyFieldsFor(group:CompanyInfoGroup): CompanyFieldDefinition[] {
  return companyFields.filter(field=>field.group===group);
}
export const companyFieldLabels = {
  upper_shareholder_id:'上级持股企业/单位名称', direct_shareholding_ratio:'上一级单位直接持股比例',
  is_largest_shareholder:'是否第一大股东', has_actual_business:'是否有实际业务',
  unpaid_capital_wan:'待实缴金额（万元）', shareholders:'各股东名称及股权比例明细',
} as const;
export const companyOfficerRoles = {
  董事长:'董事长',副董事长:'副董事长',执行董事:'执行董事',董事:'董事',职工代表董事:'其中职工代表董事',
  监事会主席:'监事会主席',监事:'监事',职工代表监事:'其中职工代表监事',法定代表人:'法定代表人',
  总经理:'总经理',副总经理:'副总经理',财务负责人:'财务负责人',董事会秘书:'董事会秘书',
} as const;
export type CompanyOfficerRole = keyof typeof companyOfficerRoles;

export type RegistryEntity = Partial<Record<CompanyField,string | null>> & {
  id:number; kind:EntityKind; name:string; aliases?:string[]; managed?:boolean; archived?:boolean; note?:string;
  custom_fields?:Record<string,string>; created_effective_date?:string | null; name_from_current?:boolean;
  upper_shareholder_id?:number|null; is_largest_shareholder?:boolean|null; has_actual_business?:boolean|null; unpaid_capital_wan?:string;
};
export interface RegistryRelation {
  id:number; kind:'relation'; type:RelationType; from_id:number; to_id:number; label?:string; ratio?:string;
  subscribed?:string; paid?:string; starts_on?:string | null; ends_on?:string | null;
  note?:string; archived?:boolean; active?:boolean;
}
export interface RegistryView {
  entities:RegistryEntity[]; relations:RegistryRelation[]; as_of:string | null;
}
export function companyShareholdings(companyId:number|undefined, entities:Map<number,RegistryEntity>, relations:RegistryRelation[]) {
  return relations.flatMap(relation => {
    if (relation.type!=='shareholding' || !relation.active || relation.to_id!==companyId) return [];
    const shareholder=entities.get(relation.from_id);
    return shareholder ? [{shareholder,relation}] : [];
  }).sort((left,right)=>left.shareholder.name.localeCompare(right.shareholder.name,'zh-CN') || left.relation.id-right.relation.id);
}
export function directShareholdingRatio(shareholdings:ReturnType<typeof companyShareholdings>, shareholderId?:number|null) {
  const ratios=new Set(shareholdings.filter(item=>item.shareholder.id===shareholderId).map(item=>item.relation.ratio));
  return ratios.size===1 ? ratios.values().next().value : undefined;
}
export interface ChangeDetails { effective_date:string|null; source:string; note:string; file_version_ids:number[] }
export const emptyChange = ():ChangeDetails => ({effective_date:null,source:'',note:'',file_version_ids:[]});
export interface Evidence { version_id:number; file_id:number; company_id:number; number:number; filename:string }
export interface RegistryChange {
  id:number; entry_id:number; kind:EntityKind|'relation'|'file'; action:string;
  effective_date:string|null; recorded_at:string; source:string; note:string; evidence:Evidence[];
  diff:Record<string,{before:unknown; after:unknown}>;
}
export interface RegistryVersion {id:number; file_id:number; number:number; filename:string; size:number; uploaded_at:string}
export interface RegistryFile {
  id:number; title:string; company_id:number; category?:string; note?:string; archived?:boolean; versions:RegistryVersion[];
}
export function isRegistryTab(value?:string|null): value is RegistryTab {
  return Boolean(value && Object.hasOwn(registryTabs,value));
}
export function registryHref(id?:number, section:RegistrySection='information', location:RegistryLocation={}) {
  const {tab,focusId,asOf}=location;
  const tabPath=tab && tab!=='companies' ? `/${tab}` : '';
  const path=id===undefined ? tabPath : `/${id}` + (section==='information' ? '' : `/${section}`);
  const query=new URLSearchParams();
  if (id!==undefined && tab) query.set('from',tab);
  if (focusId!==undefined) query.set('focus',String(focusId));
  if (asOf) query.set('as_of',asOf);
  const search=query.toString();
  return '#registry'+path+(search ? `?${search}` : '');
}
export const registryPath = '/registry';
export const entityPath = (id:number) => registryPath + '/entities/' + id;
export const filesPath = (id:number) => entityPath(id) + '/files';
export const relationPath = (id?:number) => registryPath + '/relations' + (id === undefined ? '' : '/' + id);
export const openVersionPath = (company:number, file:number, version:number) => filesPath(company) + '/' + file + '/versions/' + version + '/open';
export const entityLabel = (entity:RegistryEntity) => entity.kind === 'person' ? '人员' : entity.managed ? '管理公司' : '关联公司';
export function relationLabel(relation:RegistryRelation) {
  if (relation.type === 'shareholding') return relation.ratio ? '持股 ' + relation.ratio + '%' : '持股';
  return relation.label || relations[relation.type].label;
}
export function stamp(value:string) { return value.slice(0,16).replace('T',' '); }

export const historyFields: Record<string,string> = {
  ...Object.fromEntries(companyFields.map(field => [field.key,field.label])),
  ...companyFieldLabels,
  name:'名称', aliases:'曾用名', managed:'管理公司', archived:'停用或归档', note:'备注',
  custom_fields:'自定义信息', from_id:'起点', to_id:'终点', type:'关系类型', label:'关系名称或职务',
  ratio:'持股比例', subscribed:'认缴出资', paid:'实缴出资', starts_on:'关系开始', ends_on:'关系结束',
  project_id:'原关联项目', title:'档案名称', category:'档案类别', version:'版本', filename:'原件文件名', company_id:'所属公司',
};
export const historyActions: Record<string,string> = {create:'新增', edit:'信息变更', archive:'停用或归档', restore:'恢复', version:'上传新版'};
export function evidenceOptions(files:RegistryFile[]) {
  return files.flatMap(file => file.versions.map(version => ({
    id:version.id, label:file.title + ' · V' + version.number,
  })));
}
