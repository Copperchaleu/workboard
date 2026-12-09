export type EntityKind = 'company' | 'person';
export type RelationType = 'shareholding' | 'legal_representative' | 'position' | 'supplier' | 'partner' | 'branch' | 'other';
export type RelationGroup = 'equity' | 'people' | 'business';

export const relations: Record<RelationType, {label:string; group:RelationGroup; from:string; to:string}> = {
  shareholding:{label:'持股',group:'equity',from:'股东',to:'被持股公司'},
  legal_representative:{label:'法定代表人',group:'people',from:'任职人员',to:'任职公司'},
  position:{label:'任职',group:'people',from:'任职人员',to:'任职公司'},
  supplier:{label:'供应',group:'business',from:'供应方',to:'客户'},
  partner:{label:'合作',group:'business',from:'合作一方',to:'合作另一方'},
  branch:{label:'分支机构',group:'business',from:'总公司',to:'分支机构'},
  other:{label:'其他业务关系',group:'business',from:'关系起点',to:'关系终点'},
};
export const relationGroups = {equity:'股权',people:'任职',business:'业务往来'};
export const companyFields = [
  {key:'credit_code',label:'统一社会信用代码',max:18},
  {key:'status',label:'登记状态',max:200},
  {key:'organization_type',label:'企业类型',max:200},
  {key:'registered_capital',label:'注册资本',max:200},
  {key:'currency',label:'币种',max:200},
  {key:'founded_on',label:'成立日期',date:true},
  {key:'approved_on',label:'核准日期',date:true},
  {key:'term_start',label:'营业期限起',date:true},
  {key:'term_end',label:'营业期限止',date:true},
  {key:'authority',label:'登记机关',max:200},
  {key:'address',label:'住所',max:1000,wide:true},
  {key:'business_scope',label:'经营范围',max:10000,wide:true},
] as const;
export type CompanyField = typeof companyFields[number]['key'];

export type RegistryEntity = Partial<Record<CompanyField,string | null>> & {
  id:number; kind:EntityKind; name:string; aliases?:string[]; managed?:boolean; archived?:boolean; note?:string;
  custom_fields?:Record<string,string>; created_effective_date?:string | null; name_from_current?:boolean;
};
export interface RegistryRelation {
  id:number; kind:'relation'; type:RelationType; from_id:number; to_id:number; label?:string; ratio?:string;
  subscribed?:string; paid?:string; starts_on?:string | null; ends_on?:string | null; project_id?:number | null;
  note?:string; archived?:boolean; active?:boolean;
}
export interface RegistryView {
  entities:RegistryEntity[]; relations:RegistryRelation[]; as_of:string | null;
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
export interface RegistryProject {id:number; title:string; subject:string; company:string; project_number:string; role:string}
export const registryPath = '/registry';
export const entityPath = (id:number) => registryPath + '/entities/' + id;
export const filesPath = (id:number) => entityPath(id) + '/files';
export const relationPath = (id?:number) => registryPath + '/relations' + (id === undefined ? '' : '/' + id);
export const openVersionPath = (company:number, file:number, version:number) => filesPath(company) + '/' + file + '/versions/' + version + '/open';
export const entityLabel = (entity:RegistryEntity) => entity.kind === 'person' ? '人员' : entity.managed ? '管理主体' : '关联公司';
export function relationLabel(relation:RegistryRelation) {
  if (relation.type === 'shareholding') return relation.ratio ? '持股 ' + relation.ratio + '%' : '持股';
  return relation.label || relations[relation.type].label;
}
export function stamp(value:string) { return value.slice(0,16).replace('T',' '); }

export const historyFields: Record<string,string> = {
  ...Object.fromEntries(companyFields.map(field => [field.key,field.label])),
  name:'名称', aliases:'曾用名', managed:'管理主体', archived:'停用或归档', note:'备注',
  custom_fields:'自定义信息', from_id:'起点', to_id:'终点', type:'关系类型', label:'关系名称或职务',
  ratio:'持股比例', subscribed:'认缴出资', paid:'实缴出资', starts_on:'关系开始', ends_on:'关系结束',
  project_id:'关联项目', title:'档案名称', category:'档案类别', version:'版本', filename:'原件文件名', company_id:'所属公司',
};
export const historyActions: Record<string,string> = {create:'新增', edit:'信息变更', archive:'停用或归档', restore:'恢复', version:'上传新版'};
export function evidenceOptions(files:RegistryFile[]) {
  return files.flatMap(file => file.versions.map(version => ({
    id:version.id, label:file.title + ' · V' + version.number,
  })));
}
